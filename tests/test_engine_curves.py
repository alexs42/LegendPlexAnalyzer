"""Standard curves: the batched solver against scipy, limits, the quantifiable range, statuses."""
from __future__ import annotations

import math

import numpy as np
import pytest
from scipy.optimize import least_squares

from legendplex_analyzer.engine import curves, quant


def _series(p, seed=0, sd=0.02, levels=8, step=4.0, top=10000.0, reps=2):
    rng = np.random.default_rng(seed)
    nominal = [0.0] + [top / step ** (levels - 1 - k) for k in range(1, levels)]
    x = np.repeat(nominal, reps)
    y = curves.curve(x, p) * 10 ** rng.normal(0, sd, len(x))
    return x, y


def _scipy_best(x, y, k):
    """Reference solution: scipy's trust-region least squares from the same starting grid, best of all starts."""
    lo, hi = curves.bounds(x, y, k)
    best = None
    for th in curves._starts(x, y, k):
        th = np.clip(th, lo + 1e-9, hi - 1e-9)

        def res(t):
            return np.log10(np.clip(curves.curve(x, curves.theta_to_params(t[None], k)[0]), 1e-300, None)) - np.log10(y)

        r = least_squares(res, th, bounds=(lo, hi), method="trf", x_scale="jac", xtol=1e-12, ftol=1e-12, gtol=1e-12, max_nfev=4000)
        sse = float(np.sum(r.fun ** 2))
        if best is None or sse < best[0]:
            best = (sse, r.x)
    return best


@pytest.mark.parametrize("k", [4, 5])
@pytest.mark.parametrize("seed", [0, 1, 2])
def test_batched_solver_agrees_with_scipy(k, seed):
    p = np.array([150.0, 60000.0, 900.0, 1.1, 1.0 if k == 4 else 0.8])
    x, y = _series(p, seed)
    pb = {"x": x, "y": y}
    ours = curves.fit_many([pb], k, "relative")[0]
    sse_ref, th_ref = _scipy_best(x, y, k)
    assert ours["sse"] <= sse_ref * (1 + 1e-6) + 1e-12
    # parameters may differ where they are not identifiable; the fitted curve and the concentrations must agree
    grid = np.logspace(0, 4, 50)
    p_ref = curves.theta_to_params(th_ref[None], k)[0]
    np.testing.assert_allclose(curves.curve(grid, ours["params"]), curves.curve(grid, p_ref), rtol=2e-3)
    ys = curves.curve(np.logspace(0.5, 3.8, 20), p_ref)
    np.testing.assert_allclose(curves.inverse(ys, ours["params"]), curves.inverse(ys, p_ref), rtol=5e-3)


def test_resampled_fits_agree_with_scipy():
    p = np.array([120.0, 50000.0, 700.0, 1.0, 1.0])
    x, y = _series(p, 3)
    res = curves.fit_problems([{"x": x, "y": y, "model": "4PL", "weighting": "relative", "n_levels": 7, "seed": 5}], n_boot=50)[0]
    assert res["boot_failed"] == 0 and len(res["boots"]) == 50
    # refit one resampled data set with scipy and compare the curve
    rng = np.random.default_rng(5)
    std = res["residuals"] / np.sqrt(1 - res["leverage"])
    std = std - std.mean()
    row = rng.choice(std, size=(50, len(x)), replace=True)[0]
    ly = np.log10(curves.curve(x, res["fit"]["params"])) + row
    lo, hi = curves.bounds(x, y, 4)

    def r(t):
        return np.log10(curves.curve(x, curves.theta_to_params(t[None], 4)[0])) - ly

    ref = least_squares(r, res["fit"]["theta"], bounds=(lo, hi), method="trf", x_scale="jac", xtol=1e-12, ftol=1e-12)
    grid = np.logspace(0, 4, 40)
    np.testing.assert_allclose(curves.curve(grid, res["boots"][0]), curves.curve(grid, curves.theta_to_params(ref.x[None], 4)[0]), rtol=5e-3)


@pytest.mark.parametrize("mode", ["none", "1/y", "1/y2"])
def test_linear_weightings_reach_the_weighted_optimum(mode):
    """With weights taken from the fitted signal, no other curve has a smaller weighted sum of squares (checked with scipy)."""
    p = np.array([150.0, 60000.0, 900.0, 1.1, 1.0])
    x, y = _series(p, 4)
    r = curves.fit_problems([{"x": x, "y": y, "model": "4PL", "weighting": mode, "n_levels": 7, "seed": 1}], n_boot=20)[0]
    fit = r["fit"]
    w = curves._weights(curves.curve(x, fit["params"]), mode)
    lo, hi = curves.bounds(x, y, 4)

    def res(t):
        return (curves.curve(x, curves.theta_to_params(t[None], 4)[0]) - y) * w

    ref = least_squares(res, fit["theta"], bounds=(lo, hi), method="trf", x_scale="jac", xtol=1e-12, ftol=1e-12)
    ours = float(np.sum(res(fit["theta"]) ** 2))
    assert ours <= float(np.sum(ref.fun ** 2)) * (1 + 1e-4)
    assert r["objective"].startswith("minimises")
    if mode != "none":
        grid = np.logspace(0.5, 3.8, 20)
        assert np.all(np.abs(curves.curve(grid, fit["params"]) / curves.curve(grid, p) - 1) < 0.1)


def test_inverse_is_the_inverse_of_the_curve():
    p = np.array([100.0, 80000.0, 500.0, 1.2, 0.7])
    x = np.logspace(-1, 4, 30)
    np.testing.assert_allclose(curves.inverse(curves.curve(x, p), p), x, rtol=1e-8)
    assert curves.inverse(np.array([50.0]), p)[0] == 0.0
    assert np.isinf(curves.inverse(np.array([90000.0]), p)[0])


def test_replicate_sd_matches_duplicate_formula_and_uses_triplicates():
    rng = np.random.default_rng(0)
    pairs = [np.log10(rng.lognormal(5, 0.05, 2)) for _ in range(40)]
    d = np.array([a - b for a, b in pairs])
    sd, n = curves.replicate_sd(pairs)
    assert n == 40
    # the mean of the middle half of the squared duplicate differences, made consistent for normal deviations
    q = np.sort(d ** 2 / 2)
    q = np.sort(np.concatenate([q, q]))
    assert sd == pytest.approx(math.sqrt(curves.TRIM_FACTOR * q[20:60].mean()), rel=1e-9)
    trip = [np.log10(rng.lognormal(5, 0.05, 3)) for _ in range(200)]
    sd3, n3 = curves.replicate_sd(trip)
    assert n3 == 200 and sd3 == pytest.approx(0.05 / math.log(10), rel=0.15)


def _levels(passes, missing=()):
    return [{"level": i + 1, "nominal": 10.0 * 4 ** i, "passes": ok, "passes_as_end": ok, "missing": (i + 1) in missing}
            for i, ok in enumerate(passes)]


def test_quantifiable_range_bridges_one_missing_interior_level():
    lv = _levels([True, True, False, True, True, True, True], missing=(3,))
    rng, notes = curves.quantifiable_range(lv)
    assert rng["lo"]["level"] == 1 and rng["hi"]["level"] == 7 and rng["bridged"] == [3]
    assert notes and "bridged" in notes[0]


def test_quantifiable_range_stops_at_two_missing_levels_and_missing_ends():
    lv = _levels([True, True, False, False, True, True, True], missing=(3, 4))
    rng, _ = curves.quantifiable_range(lv)
    assert (rng["lo"]["level"], rng["hi"]["level"]) == (5, 7)
    lv = _levels([True, True, True, True, True, True, False], missing=(7,))
    rng, _ = curves.quantifiable_range(lv)
    assert rng["hi"]["level"] == 6
    lv = _levels([False, True, False, False, False, False, False])
    rng, _ = curves.quantifiable_range(lv)
    assert rng is None, "a range needs at least two passing levels"


def test_one_well_per_level_never_detects_a_signal_below_the_fitted_blank():
    # one well per level: no replicates, so the limits come from the residuals of the fit
    p = np.array([100.6, 60000.0, 900.0, 1.1, 1.0])
    x, y = _series(p, 7, reps=1)
    r = curves.fit_problems([{"x": x, "y": y, "model": "auto", "weighting": "relative", "n_levels": 7, "seed": 1}], n_boot=100)[0]
    pf = r["fit"]["params"]
    resid_sd = float(np.sqrt(np.sum(r["residuals"] ** 2) / (len(x) - 4)))
    L = curves.limits(pf, resid_sd)
    for signal in (50.0, 0.99 * pf[0]):
        st, val, bound = quant.status(signal, 300, 30, True, pf, L["lod_signal"], L["lod"], 10.0, 5000.0)
        assert st == "below LOD" and val is None
    st, val, _ = quant.status(60.0, 300, 30, True, pf, None, None, None, None)
    assert st == "limits unavailable"


def test_statuses_follow_the_order_of_checks():
    p = np.array([100.0, 60000.0, 900.0, 1.1, 1.0])
    assert quant.status(5000.0, 20, 30, True, p, 120.0, 1.0, 10.0, 5000.0)[0] == "not reportable"
    assert quant.status(5000.0, 300, 30, False, p, 120.0, 1.0, 10.0, 5000.0)[0] == "not reportable"
    assert quant.status(5000.0, 300, 30, True, p, None, None, 10.0, 5000.0)[0] == "limits unavailable"
    assert quant.status(5000.0, 300, 30, True, p, 120.0, 1.0, None, None)[0] == "limits unavailable"
    st, val, bound = quant.status(59000.0, 300, 30, True, p, 120.0, 1.0, 10.0, 5000.0)
    assert st == "above ULOQ" and val is None and bound == 5000.0
    assert quant.status(5000.0, 300, 30, True, p, 120.0, 1.0, 10.0, 5000.0)[0] == "quantifiable"


def test_censored_values_are_never_averaged():
    ents = [{"status": "below LOD", "value": None, "bound": 2.0, "draws": None},
            {"status": "below LOD", "value": None, "bound": 2.0, "draws": None},
            {"status": "detected, below LLOQ", "value": 3.0, "draws": None, "bound": None}]
    c = quant.combine(ents)
    assert c["status"] == "below LOD" and c["value"] is None and c["bound"] == 2.0
    c = quant.combine([{"status": "quantifiable", "value": 10.0, "bound": None, "draws": None},
                       {"status": "quantifiable", "value": 40.0, "bound": None, "draws": None}])
    assert c["value"] == pytest.approx(20.0) and c["cv"] > 50


def test_five_parameter_model_needs_six_levels():
    p = np.array([150.0, 60000.0, 900.0, 1.1, 0.6])
    x, y = _series(p, 2)
    keep = x <= 2500  # five non-zero levels
    r = curves.fit_problems([{"x": x[keep], "y": y[keep], "model": "5PL", "weighting": "relative", "n_levels": 5, "seed": 1}], n_boot=0)[0]
    assert r["model"] == "4PL" and "six" in r["reason"]


def test_small_standard_influence_is_stable_against_independent_fit():
    # Relative 4PL from the demonstration plate, with a discrepant standard at C3.
    x = np.repeat([0., 2.44140625, 9.765625, 39.0625, 156.25, 625., 2500., 10000.], 2)
    y = np.array([134.81797790527344, 131.78927612304688, 266.0296630859375, 264.6323699951172,
                  793.7860107421875, 748.90234375, 2658.54931640625, 9255.0380859375,
                  9358.1962890625, 10247.8974609375, 24718.888671875, 25983.1796875,
                  45185.421875, 46911.609375, 56826.1640625, 58565.166015625])
    pb = dict(x=x, y=y, x_extra=[], y_extra=[], n_levels=7, seed=1, model="4PL", weighting="relative")
    result = curves.fit_problems([pb], n_boot=0)[0]
    signal = np.array([315.6897277832086, 835.301696777345])
    fitted = curves.theta_to_params(result["fit"]["theta"][None], 4)[0]
    influence = 100 * np.max(abs(curves.inverse(signal, result["loo"][12]) / curves.inverse(signal, fitted) - 1))
    # The independent SciPy solution and residual refit give 0.01778171 percentage points.
    assert influence == pytest.approx(.01778171, abs=.0000015)
