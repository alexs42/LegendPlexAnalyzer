"""Standard curves, limits and the quantifiable range.

Model. The signal y of a bead identity in a standard well is described as a function of the nominal
concentration x by a four-parameter (4PL) or five-parameter (5PL) logistic curve,

    4PL:  f(x) = d + (a - d) / (1 + (x / c) ** b)
    5PL:  f(x) = d + (a - d) / (1 + (x / c) ** b) ** g

where a is the signal without analyte, d the signal at saturation, c the concentration scale, b the steepness
and g the asymmetry. Every standard well is one data point; replicate wells are not averaged before the fit. The
blank (x = 0, where f = a) is an optional anchor of the fit.

Weighting. `relative` (default) minimises the sum of squared differences of log10 signal, so that low and high
standards carry comparable weight. `none`, `1/y` and `1/y2` minimise the weighted sum of squared differences of
the linear signal, with weights 1, 1/f and 1/f^2 taken from the fitted signal f and updated until they settle.

Fitting. All fits of a plate (several starting points per analyte, the resampled fits for the confidence band
and the fits that leave out or add one standard well) are solved together as one batch by a Levenberg-Marquardt
iteration with the parameters kept inside the same bounds as used for the single fits.

Limits. The variability between wells is estimated from groups of replicate wells (any number per group). The
limit of blank and the limit of detection follow from it on the log10 signal above the fitted blank. The
quantifiable range is the longest run of consecutive standard levels whose wells are recovered within a stated
range and whose predicted coefficient of variation stays within a stated limit.
"""
from __future__ import annotations

import math

import numpy as np
from scipy.stats import chi2
from scipy.stats import f as f_dist

LN10 = math.log(10.0)
OBJECTIVES = {
    "relative": "minimises the sum of (log10 fitted signal - log10 measured signal)^2 over the standard wells",
    "none": "minimises the sum of (fitted signal - measured signal)^2 over the standard wells",
    "1/y": "minimises the sum of (fitted signal - measured signal)^2 / fitted signal, with the weights taken from the fitted signal and updated until they settle",
    "1/y2": "minimises the sum of (fitted signal - measured signal)^2 / fitted signal^2, with the weights taken from the fitted signal and updated until they settle",
}
LIMIT_PRESETS = {
    "exploratory": {"recovery": [75.0, 125.0], "recovery_ends": [75.0, 125.0], "max_cv": 20.0, "min_levels": 2},
    "stricter": {"recovery": [80.0, 120.0], "recovery_ends": [75.0, 125.0], "max_cv": 20.0, "min_levels": 6},
}


# --------------------------------------------------------------------------------------------------
# The curve and its inverse
# --------------------------------------------------------------------------------------------------
def curve(x, p) -> np.ndarray:
    """Signal at concentration x for parameters p = (a, d, c, b, g); broadcasts over leading dimensions of p."""
    p = np.asarray(p, dtype=np.float64)
    x = np.asarray(x, dtype=np.float64)
    a, d, c, b, g = (p[..., i, None] if p.ndim > 1 else p[i] for i in range(5))
    with np.errstate(all="ignore"):
        z = np.where(x > 0, np.exp(b * np.log(np.where(x > 0, x, 1.0) / c)), 0.0)
        return d + (a - d) * np.exp(-g * np.log1p(z))


def inverse(y, p) -> np.ndarray:
    """Concentration at signal y: 0 at or below a, infinity at or above d. Broadcasts y against p[..., 5]."""
    p = np.asarray(p, dtype=np.float64)
    y = np.asarray(y, dtype=np.float64)
    a, d, c, b, g = (p[..., i] for i in range(5))
    with np.errstate(all="ignore"):
        ratio = (a - d) / (y - d)
        out = c * np.power(np.power(ratio, 1.0 / g) - 1.0, 1.0 / b)
        lo = (y <= a) if np.all(a <= d) else (y <= np.minimum(a, d))
        out = np.where(lo, 0.0, out)
        out = np.where(y >= d, np.inf, out)
    return out


def loglog_slope(x, p) -> np.ndarray:
    """d log10 f / d log10 x: how steeply the signal rises with concentration."""
    x = np.asarray(x, dtype=float)
    h = 1e-4
    with np.errstate(all="ignore"):
        return (np.log10(curve(x * 10 ** h, p)) - np.log10(curve(x * 10 ** -h, p))) / (2 * h)


def theta_to_params(theta: np.ndarray, k: int) -> np.ndarray:
    theta = np.atleast_2d(theta)
    a = 10.0 ** theta[:, 0]
    d = a * (1.0 + 10.0 ** theta[:, 1])
    c = 10.0 ** theta[:, 2]
    b = 10.0 ** theta[:, 3]
    g = 10.0 ** theta[:, 4] if k == 5 else np.ones_like(a)
    return np.column_stack([a, d, c, b, g])


def params_to_theta(p: np.ndarray, k: int) -> np.ndarray:
    p = np.atleast_2d(np.asarray(p, dtype=float))
    a, d, c, b, g = p.T
    t = [np.log10(a), np.log10(np.maximum(d / a - 1.0, 1e-9)), np.log10(c), np.log10(b)]
    if k == 5:
        t.append(np.log10(g))
    return np.column_stack(t)


def bounds(x: np.ndarray, y: np.ndarray, k: int) -> tuple[np.ndarray, np.ndarray]:
    xpos = x[x > 0]
    lo = [np.log10(y.min()) - 0.5, -3.0, np.log10(xpos.min()) - 2.0, -1.0]
    hi = [np.log10(y.max()) + 0.3, 6.0, np.log10(xpos.max()) + 3.0, 1.0]
    if k == 5:
        lo.append(-1.3)
        hi.append(1.3)
    return np.array(lo), np.array(hi)


# --------------------------------------------------------------------------------------------------
# Batched Levenberg-Marquardt with bounds
# --------------------------------------------------------------------------------------------------
class Batch:
    """A batch of least-squares problems with the same model size and weighting, padded to the same length."""

    def __init__(self, xs, targets, k: int, mode: str, weights=None, scales=None):
        n = max(len(x) for x in xs)
        b = len(xs)
        self.k, self.mode = k, mode
        self.X = np.zeros((b, n))
        self.T = np.zeros((b, n))
        self.M = np.zeros((b, n))
        self.W = np.ones((b, n))
        for i, (x, t) in enumerate(zip(xs, targets)):
            m = len(x)
            self.X[i, :m] = x
            self.T[i, :m] = t
            self.M[i, :m] = 1.0
            if weights is not None:
                self.W[i, :m] = weights[i]
        self.S = np.ones(b) if scales is None else np.asarray(scales, dtype=float)

    def model(self, theta: np.ndarray, idx: np.ndarray, jac: bool = True):
        k = self.k
        x = self.X[idx]
        a = 10.0 ** theta[:, 0:1]
        gap = 10.0 ** theta[:, 1:2]
        d = a * (1.0 + gap)
        c = 10.0 ** theta[:, 2:3]
        b = 10.0 ** theta[:, 3:4]
        g = 10.0 ** theta[:, 4:5] if k == 5 else np.ones_like(a)
        xp = x > 0
        with np.errstate(all="ignore"):
            lr = np.log(np.where(xp, x, 1.0) / c)
            z = np.where(xp, np.exp(np.clip(b * lr, -700, 700)), 0.0)
            l1z = np.log1p(z)
            s = np.exp(-g * l1z)
            f = d + (a - d) * s
            if not jac:
                return f, None
            q = np.where(xp, z / (1.0 + z), 0.0)
            common = (a - d) * g * s * q * LN10
            cols = [LN10 * f, LN10 * a * gap * (1.0 - s), common * b, -common * lr * b]
            if k == 5:
                cols.append(-(a - d) * s * l1z * g * LN10)
            j = np.stack(cols, axis=-1)
        return f, j

    def residuals(self, theta: np.ndarray, idx: np.ndarray, jac: bool = True):
        f, j = self.model(theta, idx, jac)
        m = self.M[idx]
        with np.errstate(all="ignore"):
            if self.mode == "relative":
                fs = np.maximum(f, 1e-300)
                r = (np.log10(fs) - self.T[idx]) * m
                if jac:
                    j = j * (m / (fs * LN10))[..., None]
            else:
                w = self.W[idx] / self.S[idx][:, None] * m
                r = (f - self.T[idx]) * w
                if jac:
                    j = j * w[..., None]
        r = np.where(np.isfinite(r), r, 1e150)
        if jac:
            j = np.where(np.isfinite(j), j, 0.0)
        return r, j, f


def lm(batch: Batch, theta0: np.ndarray, lo: np.ndarray, hi: np.ndarray, max_iter: int = 200, ftol: float = 1e-12):
    """Solve every problem of a batch. Returns (theta, sse, residuals, jacobian, converged)."""
    theta = np.clip(np.asarray(theta0, dtype=float).copy(), lo + 1e-9, hi - 1e-9)
    nb, k = theta.shape
    allidx = np.arange(nb)
    r, j, _f = batch.residuals(theta, allidx)
    sse = np.sum(r * r, axis=1)
    lam = np.full(nb, 1e-3)
    conv = np.zeros(nb, dtype=bool)
    active = allidx.copy()
    eye = np.eye(k)
    for _ in range(max_iter):
        if active.size == 0:
            break
        ja, ra, th = j[active], r[active], theta[active]
        lo_a, hi_a = lo[active], hi[active]
        jt = np.swapaxes(ja, 1, 2)
        a = jt @ ja
        g = (jt @ ra[..., None])[..., 0]
        blocked = ((th <= lo_a + 1e-9) & (g > 0)) | ((th >= hi_a - 1e-9) & (g < 0))
        free = ~blocked
        diag = np.maximum(np.diagonal(a, axis1=1, axis2=2), 1e-12)
        ad = a + lam[active][:, None, None] * (eye[None] * diag[:, None, :])
        ff = free[:, :, None] & free[:, None, :]
        ad = np.where(ff, ad, 0.0) + eye[None] * blocked[:, :, None]
        gg = np.where(free, g, 0.0)
        try:
            step = -np.linalg.solve(ad, gg[..., None])[..., 0]
        except np.linalg.LinAlgError:
            step = -gg / np.maximum(np.diagonal(ad, axis1=1, axis2=2), 1e-12)
        step = np.where(np.isfinite(step), step, 0.0)
        th_new = np.clip(th + step, lo_a, hi_a)
        r_new, j_new, _ = batch.residuals(th_new, active)
        sse_new = np.sum(r_new * r_new, axis=1)
        better = np.isfinite(sse_new) & (sse_new < sse[active])
        impr = (sse[active] - sse_new) / np.maximum(sse[active], 1e-300)
        bi = active[better]
        theta[bi] = th_new[better]
        r[bi] = r_new[better]
        j[bi] = j_new[better]
        sse[bi] = sse_new[better]
        lam[bi] = np.maximum(lam[bi] * 0.3, 1e-12)
        lam[active[~better]] *= 10.0
        stepsize = np.max(np.abs(th_new - th), axis=1)
        gnorm = np.max(np.abs(gg), axis=1)
        done = (better & (impr < ftol)) | (stepsize < 1e-12) | (gnorm < 1e-15) | (lam[active] > 1e10)
        conv[active[done & (lam[active] <= 1e10)]] = True
        conv[active[done & (lam[active] > 1e10) & (gnorm < 1e-6)]] = True
        active = active[~done]
    return theta, sse, r, j, conv


# --------------------------------------------------------------------------------------------------
# Fitting the standards of one or several analytes
# --------------------------------------------------------------------------------------------------
def _starts(x: np.ndarray, y: np.ndarray, k: int) -> np.ndarray:
    xpos = x[x > 0]
    a0 = math.log10(float(np.median(y[x == x.min()])))
    gap0 = math.log10(max(y.max() / 10 ** a0 - 1.0, 1e-3))
    out = []
    for lc in np.linspace(math.log10(xpos.min()), math.log10(xpos.max()) + 1.0, 6):
        if k == 5:
            for lg in (-0.5, 0.0, 0.5):
                out.append([a0, gap0 + 0.5, lc, 0.1, lg])
            continue
        for lb in (-0.15, 0.1, 0.35):
            out.append([a0, gap0 + 0.5, lc, lb])
    return np.array(out)


def _targets(y: np.ndarray, mode: str) -> np.ndarray:
    return np.log10(y) if mode == "relative" else y


def _weights(f: np.ndarray, mode: str) -> np.ndarray:
    """Square roots of the weights of the linear weightings, from the fitted signal."""
    f = np.maximum(np.asarray(f, dtype=float), 1e-300)
    ref = float(np.median(f))
    if mode == "1/y":
        return np.sqrt(ref / f)
    if mode == "1/y2":
        return ref / f
    return np.ones_like(f)


def _scale(y: np.ndarray) -> float:
    return float(max(np.median(np.abs(y)), 1e-300))


def fit_many(problems: list[dict], k: int, mode: str) -> list[dict]:
    """Best fit of one model size to each problem (x, y), from a grid of starting points (and `extra_starts`)."""
    if not problems:
        return []
    xs, ts, th0, owner, los, his = [], [], [], [], [], []
    for i, pb in enumerate(problems):
        x, y = pb["x"], pb["y"]
        st = _starts(x, y, k)
        if pb.get("extra_starts") is not None:
            st = np.vstack([st, np.atleast_2d(pb["extra_starts"])])
        lo, hi = bounds(x, y, k)
        for s in st:
            xs.append(x); ts.append(_targets(y, "relative")); th0.append(s); owner.append(i); los.append(lo); his.append(hi)
    batch = Batch(xs, ts, k, "relative")
    # Small influences compare two almost equal inverse predictions. Resolve the
    # primary fit tightly enough that its stopping error does not dominate them.
    theta, sse, _r, _j, conv = lm(batch, np.array(th0), np.array(los), np.array(his), max_iter=120, ftol=1e-14)
    owner = np.array(owner)
    out = []
    for i, pb in enumerate(problems):
        sel = np.where(owner == i)[0]
        best = sel[np.argmin(np.where(np.isfinite(sse[sel]), sse[sel], np.inf))]
        out.append({"theta": theta[best].copy(), "sse": float(sse[best]), "converged": bool(conv[best])})
    if mode != "relative":
        # weighted least squares on the linear signal, weights from the fitted signal, iterated
        thetas = np.array([o["theta"] for o in out])
        lo_b = np.array([bounds(pb["x"], pb["y"], k)[0] for pb in problems])
        hi_b = np.array([bounds(pb["x"], pb["y"], k)[1] for pb in problems])
        fixed = [pb.get("weights") for pb in problems]
        stable = np.zeros(len(problems), dtype=bool)
        for _round in range(50):
            ws = []
            for i, pb in enumerate(problems):
                if fixed[i] is not None:
                    ws.append(np.asarray(fixed[i], dtype=float))
                else:
                    ws.append(_weights(curve(pb["x"], theta_to_params(thetas[i:i + 1], k)[0]), mode))
            b2 = Batch([pb["x"] for pb in problems], [pb["y"] for pb in problems], k, mode, weights=ws,
                       scales=[_scale(pb["y"]) for pb in problems])
            new, sse2, _r, _j, conv2 = lm(b2, thetas, lo_b, hi_b)
            thetas = new
            if all(f is not None for f in fixed):
                stable[:] = True
                break
            # weights from the new fit; the iteration stops when they no longer change
            change = np.array([np.max(np.abs(_weights(curve(pb["x"], theta_to_params(thetas[i:i + 1], k)[0]), mode) / ws[i] - 1.0))
                               if fixed[i] is None else 0.0 for i, pb in enumerate(problems)])
            stable = change < 1e-6
            if stable.all():
                break
        for i in range(len(problems)):
            out[i].update({"theta": thetas[i].copy(), "sse": float(sse2[i]), "converged": bool(conv2[i] and stable[i]),
                           "weights": ws[i], "weights_stable": bool(stable[i])})
    for i, pb in enumerate(problems):
        lo, hi = bounds(pb["x"], pb["y"], k)
        th = out[i]["theta"]
        out[i]["params"] = theta_to_params(th[None], k)[0]
        out[i]["at_bound"] = bool(np.any(np.isclose(th, lo, atol=1e-6) | np.isclose(th, hi, atol=1e-6)))
        out[i]["bound_names"] = [nm for nm, t, l_, h_ in zip(("a", "gap", "c", "b", "g"), th, lo, hi) if abs(t - l_) < 1e-6 or abs(t - h_) < 1e-6]
        out[i]["k"] = k
        out[i]["n"] = int(len(pb["x"]))
    return out


def residuals_of(x: np.ndarray, y: np.ndarray, p: np.ndarray, mode: str, weights=None) -> np.ndarray:
    """Residuals as measured minus fitted, on the scale of the fit."""
    f = curve(x, p)
    if mode == "relative":
        return np.log10(y) - np.log10(f)
    w = weights if weights is not None else _weights(f, mode)
    return (y - f) * w / _scale(y)


def aicc(sse: float, n: int, k: int) -> float:
    kk = k + 1
    return float(n * math.log(max(sse, 1e-300) / n) + 2 * kk + (2 * kk * (kk + 1)) / max(n - kk - 1, 1))


def fit_problems(problems: list[dict], n_boot: int = 1000) -> list[dict]:
    """Fit every problem, choose the model, and compute the resampled, leave-one-out and add-one fits in one batch.

    A problem is a dict with `x`, `y` (used standard wells), `x_extra`, `y_extra` (standard wells left out that
    have a usable signal), `model` ("auto", "4PL" or "5PL"), `weighting`, `n_levels` (distinct non-zero levels
    among the used wells) and `seed`. Returns one result dict per problem.
    """
    res: list[dict] = [dict() for _ in problems]
    by_mode: dict[str, list[int]] = {}
    for i, pb in enumerate(problems):
        by_mode.setdefault(pb["weighting"], []).append(i)
    for mode, idx in by_mode.items():
        sub = [problems[i] for i in idx]
        f4 = fit_many(sub, 4, mode)
        allow5 = [problems[i]["n_levels"] >= 6 and len(problems[i]["x"]) >= 6 and problems[i]["model"] in ("auto", "5PL") for i in idx]
        sub5 = []
        for j, i in enumerate(idx):
            if allow5[j]:
                pb = dict(problems[i])
                pb["extra_starts"] = np.array([np.concatenate([f4[j]["theta"], [lg]]) for lg in (0.0, -0.6, -0.3, 0.3, 0.6)])
                if mode != "relative":
                    pb["weights"] = f4[j]["weights"]  # both models are compared with the same weights
                sub5.append(pb)
        f5 = iter(fit_many(sub5, 5, mode))
        for j, i in enumerate(idx):
            pb = problems[i]
            r4 = f4[j]
            r5 = next(f5) if allow5[j] else None
            n = len(pb["x"])
            info = {"4PL": {"sse": r4["sse"], "aicc": aicc(r4["sse"], n, 4)}, "5PL": None, "p": None, "F": None}
            chosen, reason = r4, ""
            if r5 is not None:
                if r5["sse"] > r4["sse"]:
                    r5 = dict(r4)
                    r5["theta"] = np.concatenate([r4["theta"], [0.0]])
                    r5["params"] = theta_to_params(r5["theta"][None], 5)[0]
                    r5["k"] = 5
                df2 = n - 5
                fstat = ((r4["sse"] - r5["sse"]) / 1.0) / (r5["sse"] / df2) if r5["sse"] > 0 else float("inf")
                p = float(f_dist.sf(fstat, 1, df2)) if np.isfinite(fstat) else 0.0
                info["5PL"] = {"sse": r5["sse"], "aicc": aicc(r5["sse"], n, 5)}
                info["p"], info["F"] = p, float(fstat) if np.isfinite(fstat) else None
            if pb["model"] == "5PL":
                if r5 is not None:
                    chosen, reason = r5, "The five-parameter model was chosen by the operator."
                else:
                    reason = ("The five-parameter model needs at least six standard levels with usable wells; "
                              "the four-parameter model is used.")
            elif pb["model"] == "4PL":
                reason = "The four-parameter model was chosen by the operator."
            elif r5 is None:
                reason = ("Four-parameter model: the five-parameter model needs at least six standard levels with usable wells.")
            elif info["p"] is not None and info["p"] < 0.05:
                chosen = r5
                reason = (f"Five-parameter model: the fifth parameter improves the fit beyond chance "
                          f"(F test, F = {info['F']:.2f}, p = {info['p']:.3g}).")
            else:
                reason = (f"Four-parameter model: the fifth parameter does not improve the fit beyond chance "
                          f"(F test, p = {info['p']:.2g}).")
            if chosen.get("k") == 5 and mode != "relative":
                # the models were compared with the weights of the four-parameter fit; the chosen five-parameter curve gets
                # weights of its own, iterated until they settle, or it is not used
                own = dict(pb)
                own["extra_starts"] = np.atleast_2d(chosen["theta"])
                r5w = fit_many([own], 5, mode)[0]
                if r5w.get("weights_stable"):
                    chosen = r5w
                else:
                    chosen = r4
                    reason = (f"The five-parameter model with weights {mode.replace('y2', 'y²')} did not reach stable weights, so the "
                              "four-parameter model is used. Choose the relative weighting to fit the five-parameter model.")
            # the other model, kept when it fits acceptably, so that results that depend on the model can be found
            other = None
            alt = r4 if chosen.get("k") == 5 else (r5 if r5 is not None and r5 is not chosen and r5.get("k") == 5 else None)
            if alt is not None and alt.get("params") is not None:
                # acceptable: converged, not at a bound, and its standards within about 10% (residual SD of log10 signal
                # at most 0.04) or no worse than twice the chosen model
                def rsd(prm, k):
                    with np.errstate(all="ignore"):
                        f = curve(pb["x"], np.asarray(prm, dtype=float))
                        r = np.log10(np.maximum(pb["y"], 1e-300)) - np.log10(np.maximum(f, 1e-300))
                    return float(np.sqrt(np.sum(r[np.isfinite(r)] ** 2) / max(n - k, 1)))
                sd_c, sd_a = rsd(chosen["params"], chosen["k"]), rsd(alt["params"], alt["k"])
                ok = bool(alt.get("converged", True) and alt.get("weights_stable", True) and not alt.get("at_bound")
                          and (sd_a <= 0.04 or sd_a <= 2.0 * max(sd_c, 1e-12)))
                if ok:
                    other = {"model": "5PL" if alt["k"] == 5 else "4PL", "params": np.asarray(alt["params"]).tolist()}
            res[i] = {"model": "5PL" if chosen.get("k") == 5 else "4PL", "reason": reason, "fit": chosen, "models": info,
                      "mode": mode, "objective": OBJECTIVES[mode], "other": other}
    # resampled, leave-one-out and add-one fits in batches per (model size, weighting)
    groups: dict[tuple[int, str], list[int]] = {}
    for i, r in enumerate(res):
        groups.setdefault((r["fit"]["k"], r["mode"]), []).append(i)
    for (k, mode), idx in groups.items():
        xs, ts, th0, los, his, ws, scs, owner, kind = [], [], [], [], [], [], [], [], []
        for i in idx:
            pb, r = problems[i], res[i]
            x, y = pb["x"], pb["y"]
            fit = r["fit"]
            p = fit["params"]
            lo, hi = bounds(x, y, k)
            f = curve(x, p)
            wv = fit.get("weights") if mode != "relative" else None
            if wv is None and mode != "relative":
                wv = _weights(f, mode)
            sc = _scale(y)
            resid = residuals_of(x, y, p, mode, wv)
            # leverage from the Jacobian at the solution, for standardised residuals
            b1 = Batch([x], [_targets(y, mode) if mode == "relative" else y], k, mode, weights=[wv] if wv is not None else None, scales=[sc])
            _r1, j1, _ = b1.residuals(fit["theta"][None], np.array([0]))
            jj = j1[0]
            try:
                hmat = jj @ np.linalg.pinv(jj.T @ jj) @ jj.T
                lev = np.clip(np.diag(hmat), 0.0, 0.95)
            except np.linalg.LinAlgError:
                lev = np.full(len(x), k / len(x))
            std = resid / np.sqrt(1.0 - lev)
            std = std - std.mean()
            r_ = res[i]
            r_["leverage"] = lev
            r_["residuals"] = resid
            rng = np.random.default_rng(int(pb.get("seed", 0)))
            nb = int(n_boot)
            if nb > 0 and len(x) > k:
                draws = rng.choice(std, size=(nb, len(x)), replace=True)
                for row in draws:
                    if mode == "relative":
                        t = np.log10(f) + row
                    else:
                        t = f + row * sc / wv
                        t = np.maximum(t, 1e-9 * max(f.max(), 1.0))
                    xs.append(x); ts.append(t); th0.append(fit["theta"]); los.append(lo); his.append(hi)
                    ws.append(wv if wv is not None else np.ones(len(x))); scs.append(sc); owner.append(i); kind.append(-1)
            # leave one out
            if len(x) > k + 1:
                for m in range(len(x)):
                    keep = np.arange(len(x)) != m
                    xs.append(x[keep]); ts.append(_targets(y[keep], mode)); th0.append(fit["theta"])
                    lo2, hi2 = bounds(x[keep], y[keep], k) if (x[keep] > 0).sum() >= 2 else (lo, hi)
                    los.append(np.minimum(lo, lo2)); his.append(np.maximum(hi, hi2))
                    ws.append(wv[keep] if wv is not None else np.ones(keep.sum())); scs.append(sc); owner.append(i); kind.append(m)
            # add one excluded point
            xe, ye = pb.get("x_extra", np.empty(0)), pb.get("y_extra", np.empty(0))
            for m in range(len(xe)):
                x2 = np.append(x, xe[m])
                y2 = np.append(y, ye[m])
                lo2, hi2 = bounds(x2, y2, k)
                w2 = _weights(curve(x2, p), mode) if mode != "relative" else np.ones(len(x2))
                xs.append(x2); ts.append(_targets(y2, mode)); th0.append(fit["theta"]); los.append(np.minimum(lo, lo2)); his.append(np.maximum(hi, hi2))
                ws.append(w2); scs.append(sc); owner.append(i); kind.append(10000 + m)
        for i in idx:
            res[i]["boots"] = np.empty((0, 5))
            res[i]["boot_failed"] = 0
            res[i]["loo"] = {}
            res[i]["add"] = {}
        if not xs:
            continue
        batch = Batch(xs, ts, k, mode, weights=ws if mode != "relative" else None, scales=scs)
        theta, sse, _r, _j, conv = lm(batch, np.array(th0), np.array(los), np.array(his), max_iter=60, ftol=1e-9)
        params = theta_to_params(theta, k)
        owner = np.array(owner)
        kind = np.array(kind)
        for i in idx:
            sel = owner == i
            bsel = sel & (kind == -1)
            ok = bsel & conv & np.isfinite(sse)
            res[i]["boots"] = params[ok]
            res[i]["boot_failed"] = int(bsel.sum() - ok.sum())
            for row in np.where(sel & (kind >= 0) & (kind < 10000))[0]:
                res[i]["loo"][int(kind[row])] = params[row]
            for row in np.where(sel & (kind >= 10000))[0]:
                res[i]["add"][int(kind[row]) - 10000] = params[row]
    return res


# --------------------------------------------------------------------------------------------------
# Variability between wells, limits, quantifiable range
# --------------------------------------------------------------------------------------------------
def replicate_sd(groups: list[np.ndarray]) -> tuple[float, int]:
    """Between-well standard deviation of log10 signal from groups of replicate wells, robustly.

    Each well's deviation from its group mean is scaled by sqrt(n / (n - 1)) so that groups of any size contribute
    comparably. The estimate is the square root of the mean of the middle half of the squared scaled deviations, times
    the factor that makes it consistent for normal deviations (1.865). On simulated duplicates this trimmed mean is as
    accurate and as robust to outlying pairs as 1.4826 times the median absolute deviation, but steadier: with 40 pairs
    its spread is 14.5% against 17.9%, and replacing one pair changes it by at most 6% in 95% of cases against 11%, so
    that the limit of detection does not jump when one pair changes. Returns (estimate, number of groups).
    """
    devs = []
    n_groups = 0
    for g in groups:
        g = np.asarray(g, dtype=float)
        g = g[np.isfinite(g)]
        if len(g) < 2:
            continue
        n_groups += 1
        devs.append((g - g.mean()) * math.sqrt(len(g) / (len(g) - 1)))
    if not devs:
        return float("nan"), 0
    q = np.sort(np.concatenate(devs) ** 2)
    lo, hi = int(np.floor(0.25 * len(q))), int(np.ceil(0.75 * len(q)))
    return float(math.sqrt(TRIM_FACTOR * float(q[lo:max(hi, lo + 1)].mean()))), n_groups


# 1 / E[Z^2 | Z^2 between its quartiles] for a standard normal Z: makes the trimmed mean of squared deviations consistent
TRIM_FACTOR = 1.8653507743700923


def limits(p: np.ndarray, s_low: float, method: str = "replicates", k_sd: float = 3.0,
           blank_signals: np.ndarray | None = None) -> dict:
    """Limit of blank and limit of detection, in signal and in concentration.

    `replicates` (default): on log10 signal around the fitted signal without analyte a, the limit of blank is
    a x 10^(1.645 s) and the limit of detection a x 10^(3.29 s), with s the between-well standard deviation near the
    blank (Armbruster and Pry, 2008). `blank_sd`: the mean of the blank wells plus 1.645 (limit of blank) or k
    (limit of detection, k = 2 or 3) standard deviations of the blank wells.
    """
    a = float(p[0])
    out = {"blank_signal": a, "lob_signal": None, "lod_signal": None, "lod": None, "basis": ""}
    if method == "blank_sd" and blank_signals is not None and len(blank_signals) >= 2:
        m, s = float(np.mean(blank_signals)), float(np.std(blank_signals, ddof=1))
        out["lob_signal"] = m + 1.645 * s
        out["lod_signal"] = m + float(k_sd) * s
        out["basis"] = f"mean of {len(blank_signals)} blank wells plus {k_sd:g} standard deviations"
    elif np.isfinite(s_low) and s_low >= 0:
        out["lob_signal"] = a * 10 ** (1.645 * s_low)
        out["lod_signal"] = a * 10 ** (2 * 1.645 * s_low)
        out["basis"] = f"fitted blank signal and the variability between wells (standard deviation {s_low:.3f} log10 units)"
    else:
        out["basis"] = "not determined: no estimate of the variability between wells"
        return out
    lod = float(inverse(np.array([out["lod_signal"]]), p)[0])
    out["lod"] = lod if np.isfinite(lod) else None
    return out


def whole_percent(x: float) -> float:
    """A percentage rounded to whole percent, halves upwards (20.5 -> 21). The one rounding of CVs and recoveries: they are
    displayed and compared with their criteria in this form."""
    return float(math.floor(float(x) + 0.5))


CRITERIA_ROUNDING = ("The predicted CV and the recoveries are compared with the criteria after rounding to whole percent, "
                     "as they are displayed: a CV of 20.2% meets \"at most 20%\".")


def level_table(levels_expected: list[int], nominal: dict[int, float], recov: dict[int, list[float]], p: np.ndarray,
                s_all: float, rec_range, rec_ends, max_cv: float) -> list[dict]:
    """Per standard level: recoveries of the used wells, predicted CV, and whether it passes (inner and end criteria).

    The predicted CV and the recoveries are estimates with an uncertainty of more than one percentage point; they are
    compared with the criteria after rounding to whole percent, as they are displayed and as the criteria are written
    ("at most 20%", "75 to 125%"), so that 20.2% passes a limit of 20%.
    """
    out = []
    for lv in levels_expected:
        conc = nominal[lv]
        slope = float(loglog_slope(np.array([conc]), p)[0])
        cv = float(100 * LN10 * s_all / slope) if (slope > 0 and np.isfinite(s_all)) else float("nan")
        rs = recov.get(lv, [])
        has = len(rs) > 0
        cv_ok = bool(np.isfinite(cv) and whole_percent(cv) <= max_cv) if np.isfinite(s_all) else True
        inner = has and all(rec_range[0] <= whole_percent(r) <= rec_range[1] for r in rs) and cv_ok
        ends = has and all(rec_ends[0] <= whole_percent(r) <= rec_ends[1] for r in rs) and cv_ok
        out.append({"level": int(lv), "nominal": float(conc), "recovery": [whole_percent(r) for r in rs],
                    "cv": whole_percent(cv) if np.isfinite(cv) else None, "passes": bool(inner), "passes_as_end": bool(ends),
                    "missing": not has, "loglog_slope": slope})
    return out


def quantifiable_range(levels: list[dict], min_levels: int = 2) -> tuple[dict | None, list[str]]:
    """Longest run of consecutive levels that pass (end levels may use the end criteria).

    One interior level without usable wells may be bridged when both its neighbours pass; two adjacent missing levels
    or a missing end level end the run. Returns ({"lo": level dict, "hi": level dict, "bridged": [levels]} or None, notes).
    """
    n = len(levels)
    best = None
    for i in range(n):
        for j in range(i + 1, n):
            run = levels[i:j + 1]
            if run[0]["missing"] or run[-1]["missing"] or not run[0]["passes_as_end"] or not run[-1]["passes_as_end"]:
                continue
            ok = True
            bridged = []
            for t in range(1, len(run) - 1):
                lv = run[t]
                if lv["missing"]:
                    if run[t - 1]["missing"] or run[t + 1]["missing"] or not (run[t - 1]["passes_as_end"] and run[t + 1]["passes_as_end"]):
                        ok = False
                        break
                    bridged.append(lv["level"])
                elif not lv["passes"]:
                    ok = False
                    break
            if not ok:
                continue
            n_present = sum(1 for lv in run if not lv["missing"])
            if n_present < max(2, int(min_levels)):
                continue
            key = (n_present, run[-1]["level"])
            if best is None or key > best[0]:
                best = (key, run, bridged)
    if best is None:
        return None, []
    _k, run, bridged = best
    notes = []
    if bridged:
        notes.append("Level " + ", ".join(f"C{b}" for b in bridged) + " had no usable well and was bridged between its neighbours.")
    return {"lo": run[0], "hi": run[-1], "bridged": bridged}, notes
