"""Gates: ellipse geometry, the enclosing ellipse, identity bands by ladder matching, and scale independence."""
from __future__ import annotations

import math

import numpy as np
import pytest

from legendplex_analyzer.engine import gating, signals


def test_ellipse_membership_matches_its_matrix():
    e = gating.Ellipse(100.0, 50.0, 20.0, 8.0, 30.0)
    m = e.matrix()
    e2 = gating.Ellipse.from_matrix([100.0, 50.0], m)
    assert (e2.rx, e2.ry) == pytest.approx((20.0, 8.0)) and e2.angle == pytest.approx(30.0)
    rng = np.random.default_rng(0)
    pts = rng.uniform([60, 20], [140, 80], (5000, 2))
    d = pts - [100, 50]
    inside = np.einsum("ij,jk,ik->i", d, np.linalg.inv(m), d) <= 1
    assert np.array_equal(e.contains(pts[:, 0], pts[:, 1]), inside)
    bx, by = e.boundary(721)
    assert np.allclose(np.einsum("ij,jk,ik->i", np.column_stack([bx, by]) - [100, 50], np.linalg.inv(m), np.column_stack([bx, by]) - [100, 50]), 1)


def test_min_volume_ellipse_encloses_and_is_nearly_minimal():
    rng = np.random.default_rng(1)
    th = np.linspace(0, 2 * np.pi, 200)
    pts = np.column_stack([30 * np.cos(th), 10 * np.sin(th)]) * (1 + 0.01 * rng.standard_normal((200, 1)))
    c, m = gating.min_volume_ellipse(pts)
    d = pts - c
    assert np.max(np.einsum("ij,jk,ik->i", d, np.linalg.inv(m), d)) <= 1 + 1e-9
    area = math.pi * math.sqrt(np.linalg.det(m))
    _c, m_ref = gating.min_volume_ellipse(pts, max_iter=200000, tol=1e-9)
    assert area <= math.pi * math.sqrt(np.linalg.det(m_ref)) * 1.002


def test_robust_center_ignores_a_minority_cluster():
    rng = np.random.default_rng(2)
    main = rng.multivariate_normal([1000, 400], [[400, 120], [120, 300]], 4000)
    other = rng.multivariate_normal([1300, 600], [[400, 0], [0, 300]], 600)
    c, s = gating.robust_center_cov(np.vstack([main, other]), start=[1000, 400])
    assert np.allclose(c, [1000, 400], atol=3)
    assert s[0, 0] == pytest.approx(400, rel=0.15)


def _peaks(positions, counts, sd=0.02, seed=0):
    rng = np.random.default_rng(seed)
    return np.concatenate([rng.normal(p, sd, n) for p, n in zip(positions, counts)])


def test_ladder_flags_an_extra_peak_instead_of_dropping_a_weak_bead():
    # three beads expected; four peaks, one of them small (case from the design review)
    lv = _peaks([3.3, 3.6, 3.9, 4.2], [300, 50, 300, 300])
    bands, info = gating.derive_bands([lv[i::8] for i in range(8)], ["A4", "A5", "A6"])
    assert info["ambiguous"], "the operator must decide which peaks are the beads"
    # the decision item shows the assignment by intensity and, as the alternative, the evenly spaced ladder
    readings = [info["assignment"], info["alternative"]]
    regular = [r for r in readings if all(v is not None for v in r.values()) and
               np.ptp(np.diff(sorted(r.values()))) < 0.05]
    assert regular, readings


def test_ladder_with_skipped_bead_numbers():
    # A4, A5, A6, A7, A8, A10 at the levels of the reference ladder, shifted and slightly stretched
    ids = ["A4", "A5", "A6", "A7", "A8", "A10"]
    pos = 3.0 + 1.03 * gating.expected_positions(ids, "A")
    lv = _peaks(pos, [400] * 6, seed=1)
    bands, info = gating.derive_bands([lv], ids, "A")
    assert not info["ambiguous"], info["message"]
    for b, p in zip(ids, pos):
        assert bands[b]["center"] == pytest.approx(p, abs=0.01)


def test_ladder_with_a_missing_bead_places_it_where_the_ladder_predicts():
    ids = ["B2", "B3", "B4", "B5", "B6", "B7", "B9"]
    pos = 3.1 + gating.expected_positions(ids, "B")
    lv = _peaks([p for b, p in zip(ids, pos) if b != "B5"], [400] * 6, seed=2)
    bands, info = gating.derive_bands([lv], ids, "B")
    assert info["ambiguous"] and "B5" in info["message"]
    assert bands["B5"]["found"] is False
    assert bands["B5"]["center"] == pytest.approx(pos[3], abs=0.05)


def test_bands_never_overlap():
    lv = _peaks([3.0, 3.15, 3.3], [400, 400, 400], sd=0.03, seed=3)
    bands, _ = gating.derive_bands([lv], ["A1", "A2", "A3"])
    b = {k: (v["lo"], v["hi"]) for k, v in bands.items()}
    assert gating.bands_overlap(b, ["A1", "A2", "A3"]) == []


def test_identity_bands_are_pure_on_a_simulated_plate(plate_factory):
    """Event-level purity and recovery per bead identity, not only counts."""
    state, eng, an, truth = plate_factory("lin20", 3, ())
    ids = [b["id"] for b in state["session"]["panel"]["beads"]]
    for w in ("C4", "H1", "E9"):
        lab = eng.labels(state, w)
        true_id = truth["events"][w]
        for i, b in enumerate(ids):
            got = lab["bead"] == i
            assert got.sum() > 0
            purity = np.mean(true_id[got] == i)
            in_gate = (lab["size"] >= 0) & (true_id == i)
            recovery = np.mean(got[in_gate]) if in_gate.any() else 1.0
            assert purity >= 0.99, (w, b, purity)
            assert recovery >= 0.97, (w, b, recovery)


@pytest.mark.parametrize("instrument", ["log4", "lin18", "lin20", "lin22", "lin24"])
def test_scale_independence_counts_and_signals(plate_factory, instrument):
    """On every instrument profile, gated counts lie within 5% of the ideal gate and signals within 3% of the truth."""
    state, eng, an, truth = plate_factory(instrument, 2, (), 200)
    cols = an["signals"]["columns"]
    sig = {(r[0], r[1]): dict(zip(cols, r)) for r in an["signals"]["rows"]}
    cnt, sg = [], []
    for t in truth["beads"]:
        r = sig[(t["well"], t["bead"])]
        cnt.append(r["n"] / t["n_core"] - 1)
        sg.append(r["signal"] / t["signal"] - 1)
    cnt, sg = np.abs(cnt), np.abs(sg)
    assert cnt.max() <= 0.05, f"largest count error {100 * cnt.max():.1f}%"
    assert np.percentile(sg, 99) <= 0.03 and sg.max() <= 0.05, f"signal errors: 99th percentile {100 * np.percentile(sg, 99):.1f}%, largest {100 * sg.max():.1f}%"
    assert all(g is not None for g in an["plate"]["gates"].values())


def test_dequantise_spreads_values_on_a_grid_only():
    rng = np.random.default_rng(4)
    grid = 10 ** (np.floor(1024 * np.log10(rng.uniform(400, 700, 5000)) / 4) * 4 / 1024)
    out = gating.dequantise(grid, 1)
    assert len(np.unique(out)) > 0.9 * len(out)
    assert np.max(np.abs(out / grid - 1)) < 0.01
    cont = rng.uniform(400, 700, 5000)
    assert np.array_equal(gating.dequantise(cont, 1), cont)


def test_reporter_scale_is_log_above_noise_and_linear_near_zero():
    w = 50.0
    v = np.array([-100.0, 0.0, 100.0, 1e4, 1e6])
    t = signals.transform(v, w)
    np.testing.assert_allclose(signals.untransform(t, w), v, rtol=1e-9, atol=1e-6)
    assert t[-1] == pytest.approx(6.0, abs=1e-3)
    assert np.all(np.diff(t) > 0)


def test_slices_preserve_the_identity_of_a_peak_that_moves_a_full_band():
    rng = np.random.default_rng(332)
    centers = [3., 3.2, 3.6]
    bands = {b: (10**(x - .065), 10**(x + .065)) for b, x in zip(("A4", "A5", "A6"), centers)}
    first = rng.normal(np.repeat(centers, 400), .015)
    rng.shuffle(first)
    # In the second half A4 lands exactly on the original A5 peak.
    logc = np.r_[first, first + .2]
    chk = gating.well_dye_shift(logc, bands)
    assert chk["varied"] and chk["uncertain"] == ["A5"]
    assert chk["slice_foreign"]["A5"] == pytest.approx(.5, abs=.03)
    assert chk["from"]["A5"] == "A4"


def test_same_overlap_can_change_one_reporter_median_and_leave_another_intact():
    rng = np.random.default_rng(332)
    logc = rng.normal(np.repeat([3., 3.2], 2000), .02)
    bands = {"A4": (10**2.93, 10**3.07), "A5": (10**3.13, 10**3.27)}
    edited = {"A4": (10**2.93, 10**3.02), "A5": (10**3.03, 10**3.27)}
    order = rng.permutation(len(logc))
    # A small minority of low reporters tips a nearly even split in A5.
    reporter = np.repeat([100., 200., 400.], [2000, 970, 1030])
    def check(values, **options):
        return gating.well_dye_shift(logc[order], bands, effective=edited, reporter=values[order], **options)

    steady = check(np.ones(len(logc)))
    sensitive = check(reporter)
    assert .03 < steady["foreign"]["A5"] < .10
    assert steady["foreign"] == sensitive["foreign"]
    assert steady["effect"]["A5"] == 0 and not steady["uncertain"]
    assert sensitive["effect"]["A5"] == pytest.approx(.5) and sensitive["uncertain"] == ["A5"]
    assert not check(reporter, median_limit=.6)["uncertain"]
    assert check(np.ones(len(logc)), foreign_limit=.02)["uncertain"] == ["A5"]


@pytest.mark.parametrize("count", [40, 200, 1500])
def test_width_without_neighbouring_events_does_not_put_identity_in_doubt(count):
    rng = np.random.default_rng(count)
    bands = {"B2": (10**2.88, 10**3.12), "B3": (10**3.41, 10**3.65)}
    ref = {b: [*edges, .022, 0.] for b, edges in bands.items()}
    logc = rng.normal(np.repeat([3., 3.53], count), .045)
    rng.shuffle(logc)
    chk = gating.well_dye_shift(logc, bands, reference=ref)
    assert chk["broad"] and not chk["review"] and not chk["uncertain"]
    assert max(chk["foreign"].values()) < .001
