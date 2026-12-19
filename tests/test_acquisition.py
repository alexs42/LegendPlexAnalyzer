"""Generate complete FCS plates with changes in acquisition order.

Run as a script with a seed and number of plates to repeat the larger study.
The first 1,050 plates are clean (700 with variable widths), followed by 700
with sustained changes and 2,100 with pulses or steps. Score the first offered
fit to the target well against the same event labels.
"""
from concurrent.futures import ProcessPoolExecutor
import json
import sys
import tempfile
from unittest.mock import patch

import numpy as np
import pytest

from legendplex_analyzer.engine import analysis, gating, importer, panels, session, simulate


CODES = [f"A{i}" for i in range(4, 11)] + [f"B{i}" for i in range(2, 10)]
PAIRS = [(a, b) for a, b in zip(CODES, CODES[1:]) if a[0] == b[0]]
SCENARIOS = ["clean"] * 15 + ["steady", "stretch", "step", "ramp", "broaden"] * 2


# Median within-band log10 spreads from the public Attune sets, rounded.
# A9 and B8 are interpolations, absent from those kits.
WIDTHS = dict(zip(CODES, [.031, .026, .023, .022, .020, .016, .011,
                          .073, .037, .024, .021, .020, .018, .017, .016]))


def clean_widths(panel):
    # Some simulated kits put extra codes between resolved real peaks.
    # Keep at least seven nominal SDs between neighbours (just over five
    # at 1.35x). Wider overlapping draws are separate positive controls.
    widths = WIDTHS.copy()
    for size, ids in panels.classes(panel).items():
        for a, b, gap in zip(ids, ids[1:], np.diff(gating.expected_positions(ids, size))):
            widths[a] = min(widths[a], gap / 7)
            widths[b] = min(widths[b], gap / 7)
    return widths


def plate(i, seed, folder, refit=False, widths=None, spread=.10, audit=False, pulse=None):
    rng = np.random.default_rng(seed)
    profile = list(simulate.INSTRUMENTS)[i % 5]
    scenario = SCENARIOS[(i // 70) % len(SCENARIOS)]
    n = 1 + i // 5 % 14
    pair = PAIRS[(i // 70 + n) % len(PAIRS)] if n > 1 else ()
    codes = sorted([*pair, *rng.choice([c for c in CODES if c not in pair], n - len(pair), replace=False).tolist()],
                   key=CODES.index)
    names = list(simulate._DEMO_CONC) + ["IL-18"]
    panel = panels.validate(dict(name="Study", top_confirmed=True, standards=dict(levels=8, step=4),
                                 beads=[dict(id=c, size=c[0], analyte=names[j], top=10000) for j, c in enumerate(codes)]))
    ag, db = [(0., 0.), (.06, .08), (.14, .24)][seed % 3]
    design = dict(simulate.DEMO_DESIGN, panel=panel, donors=["X", "Y"], groups=["LPS"], dilutions=[2],
                  bead_weights={c: float(rng.uniform(.22, 1.45)) for c in codes}, doublet_fraction=ag, debris_fraction=db)
    target = str(rng.choice(["A3", "A4", "A5", "A6"]))
    defects = []
    if scenario == "clean" and i // 70 % 3 != 0:
        # Dim peaks are wider on the Attune files. The brightest peaks can
        # stay sharply resolved even at the higher rate or with few beads.
        design.update(classification_sd=widths or clean_widths(panel), classification_sd_spread=spread,
                      classification_scale={target: 1.35})
        kind = (i // 70 + n) % 3
        if kind == 0:
            defects = [dict(well=target, kind="few_beads")]
        elif kind == 1:
            design["acquisition_seconds"] = {target: 12}
        else:
            design["concentrations"] = {a: {"LPS": 1.} for a in names}
    if pulse:
        scenario, start, duration, cycles = pulse
        design.update(beads_per_analyte=(135, 325), doublet_fraction=.06,
                      debris_fraction=.08, donor_sd_log10=.13)
        if pair:
            design["bead_weights"].update(dict(zip(pair, rng.permutation([.44, 1.31]).tolist())))
    prof = simulate.INSTRUMENTS[profile]
    write = simulate._fcs.write_fcs

    def record(path, data, channels, kw, **opts):
        if kw["$WELLID"] == target and scenario != "clean":
            roles = {key: prof["channels"].index(ch) for key, ch in prof["roles"].items()}
            x = data[:, roles["cls"]]
            log = prof["datatype"] == "I"
            t = np.linspace(0., 1., len(x))
            sign = rng.choice([-1, 1])
            delta = sign * rng.uniform(.035, .15)
            if pulse:
                t = data[:, roles["t"]]
                t = (t - t.min()) / np.ptp(t)
                # Exercise movement onto a neighbour as well as partial steps.
                gap = np.diff(gating.expected_positions(list(pair), pair[0][0]))[0] if pair else .15
                delta = sign * min(.19, gap * rng.uniform(.6, 1.18))
                active = (t >= start) & (t <= start + duration)
                if cycles > 1:
                    active = ((cycles*t - start) % 1) < duration
                delta *= active
            if scenario == "stretch":
                u = x / 256 if log else np.log10(np.maximum(x, 1))
                delta = .01 + sign * rng.uniform(.035, .105) * (u - np.median(u))
            if scenario == "step":
                delta *= t >= rng.uniform(.25, .84)
            if scenario == "ramp":
                delta *= t
            if scenario == "broaden":
                width = rng.uniform(.024, .062)
                if seed % 2:
                    width *= t >= rng.uniform(.15, .75)
                delta = delta / 4 + rng.normal(0., width, len(t))
            x[:] = np.clip(np.rint(x + 256*delta), 0, 1023) if log else x * 10**delta
            if "cls_h" in roles:
                data[:, roles["cls_h"]] *= 10**delta
        return write(path, data, channels, kw, **opts)

    with patch.object(simulate._fcs, "write_fcs", record):
        _, truth = simulate.make_plate(design, profile, seed, defects, folder=folder)
    state, provider = importer.open_folder(folder)
    engine = analysis.Engine(provider, strict=True, n_boot=0)
    an = engine.compute(state)
    info = dict(i=i, seed=seed, profile=profile, scenario=scenario, target=target, codes=codes)
    if pulse:
        info.update(start=start, duration=duration, cycles=cycles)
    result = _score(engine, state, an, truth, info)
    if refit or audit:
        # Test the offered fit against exactly the same plate and event labels.
        item = next((it for it in an["review"] if it["id"] in
                     (f"identity:{target}", f"gate:{target}:band-loss", f"gate:{target}:displaced")
                     and it["actions"][0]["edit"].get("bands")), None)
        if refit:
            assert item, result
        if item:
            fit, keep = (a["edit"] for a in item["actions"][:2])
            try:
                state = engine.apply(state, [fit])
            except session.EditError as error:
                if refit:
                    raise
                result["refused"] = str(error)
                return result
            an = engine.compute(state)
            fitted = _score(engine, state, an, truth, info)
            if any(it["id"] == item["id"] for it in an["review"]) and not item["id"].endswith(":displaced"):
                # A previous acknowledgement cannot exempt a repeated refit.
                state = engine.apply(state, [keep, fit])
                an = engine.compute(state)
                assert _score(engine, state, an, truth, info) == fitted
            if refit:
                return fitted
            result["refit"] = fitted
    return result


def _score(engine, state, an, truth, info):
    target, codes = info["target"], info["codes"]
    ctx = engine._context(state)
    def table(key):
        return {tuple(row[:2]): dict(zip(an[key]["columns"], row)) for row in an[key]["rows"]}
    sig, conc = table("signals"), table("concentrations")
    items = [it for it in an["review"] if not it.get("resolved") and (it.get("wells") or it.get("beads"))]
    result = dict(**info,
                  pairs=len(truth["beads"]), errors=0, silent=[], held=0, quant=0, misses=[],
                  identity=[it["id"] for it in items if it["id"].startswith("identity:")])
    result["unflagged_max"] = [0.0, 0.0, 0.0]
    result["target_foreign"] = {}
    result["band_loss"] = [it["id"] for it in items if it["id"].endswith(":band-loss")]
    result["tails"] = {it["id"]: it["wells"] for it in items if it["id"].startswith("gate:tails:")}
    for t in truth["beads"]:
        w, b = t["well"], t["bead"]
        r, c = sig[w, b], conc[w, b]
        picked = ctx["gating"][w]["bead"] == ctx["bead_index"][b]
        who = truth["events"][w][picked]
        who = who[who >= 0]
        mix = float(np.mean(who != codes.index(b))) if len(who) else 0.
        if w == target:
            result["target_foreign"][b] = mix
        held = c["status"] in ("identity uncertain", "not reportable")
        result["held"] += int(c["status"] == "identity uncertain")
        covered = any((not it["wells"] or w in it["wells"]) and (not it["beads"] or b in it["beads"]) for it in items)
        if not covered and not held and t["n_core"] and t["signal"]:
            errors = [abs(r["n"]/t["n_core"]-1), abs((r["signal"] or 0.)/t["signal"]-1), mix]
            result["unflagged_max"] = list(map(max, errors, result["unflagged_max"]))
        if (abs(r["n"] - t["n_core"]) > .2 * t["n_core"] or
                abs((r["signal"] or 0.) - t["signal"]) > .2 * t["signal"] or mix > .2):
            result["errors"] += 1
            if not held and not covered:
                result["silent"].append([w, b, r["n"], t["n_core"], mix])
        if t["type"] == "sample" and c["status"] == "quantifiable":
            result["quant"] += 1
            if not covered and abs(c["in_well"] / t["conc"] - 1) > .2:
                result["misses"].append([w, b, t["conc"], c["in_well"], float(truth["curves"][b][2])])
    return result


@pytest.mark.parametrize("i", [15, 44, 68, 70, 109, 114, 138, 17*70+21, 18*70+50, 19*70+64])
def test_generated_acquisitions(i, tmp_path):
    result = plate(i, 9150200+i, tmp_path)
    assert not result["silent"], result
    if result["scenario"] == "clean":
        assert not result["identity"] and not result["held"], result
    else:
        assert "identity:" + result["target"] in result["identity"], result


@pytest.mark.parametrize("i,spread,bright,items", [
    (176, .14, [.016, .013, .012], ["identity:A5"]),
    (734, .14, [.016, .013, .012], ["identity:A4", "identity:A5"]),
    (734, .10, [.013, .011, .010], ["identity:A5"]),
])
def test_centered_broadening_can_still_mix_close_peaks(i, spread, bright, items, tmp_path):
    # Deliberately allow A8 tails in A9, even without a centre shift.
    widths = dict(zip(CODES, [.032, .026, .024, .021, *bright,
                              .053, .036, .025, .022, .020, .018, .016, .015]))
    result = plate(i, 16726031+i, tmp_path, widths=widths, spread=spread, audit=True)
    assert result["target_foreign"]["A9"] > (.20 if spread == .14 else .10)
    assert result["identity"] == items
    assert result["held"] and not result["silent"]
    if spread == .10:
        assert result["refit"]["target_foreign"]["A9"] > .20
        assert result["refit"]["held"] and not result["refit"]["silent"]


def test_broad_isolated_peak_can_lose_counts_without_mixing(tmp_path):
    result = plate(90, 16726031+90, tmp_path)
    assert "H2" in result["tails"]["gate:tails:B2"]
    assert not result["identity"] and not result["held"] and not result["silent"]


def test_count_loss_survives_acknowledgement_and_refit_of_a_single_bead(tmp_path):
    i = 1191
    result = plate(i, 16726031+i, tmp_path, refit=True)
    assert not result["identity"] and not result["held"]
    assert result["band_loss"] == [f"gate:{result['target']}:band-loss"]
    assert not result["silent"]


@pytest.mark.parametrize("scenario", [17, 18, 19])
def test_ambiguous_acquisitions_stay_withheld_after_refitting(scenario, tmp_path):
    i = scenario*70 + 64
    result = plate(i, 15259431+i, tmp_path, refit=True)
    assert "identity:" + result["target"] in result["identity"], result
    assert result["held"] and not result["silent"], result


def pulse_case(j, seed, folder):
    """Cycle through all integer percentages from 3 to 100 at varying positions."""
    rng = np.random.default_rng(seed)
    kind = ["pulse", "early", "late", "train"][j % 4]
    duration = (3 + (j // 4) % 98) / 100
    if j >= 1568:
        duration = rng.uniform(.03, .25)
    cycles = int(rng.integers(3, 21)) if kind == "train" else 1
    start = {"early": 0., "late": 1. - duration}.get(kind, rng.uniform(0, 1 - duration))
    # Include short ladders as well as all five profiles and panel sizes.
    i = (j % 1050) if j % 3 else (j % 5 + 5 + 70 * ((j // 5) % 15))
    return plate(i, seed, folder, audit=True, pulse=(kind, start, duration, cycles))


def study(args):
    with tempfile.TemporaryDirectory() as folder:
        i, seed = args
        if i >= 1750:
            return pulse_case(i - 1750, seed, folder)
        return plate(i, seed, folder, audit=True)


def test_refitting_never_implies_acceptance_of_the_new_evidence():
    from legendplex_analyzer.server.app import resolutions_for
    from legendplex_analyzer.export.workbook import resolution_of

    for well in ["B2", "A3", "H12"]:
        for action in [dict(type="refit_gate", size="all", bands=True, scope=well),
                       dict(type="refit_band", bead="B8", scope=well)]:
            item = {"id": "identity:" + well, "actions": [{"label": "Fit", "edit": action}]}
            assert resolutions_for([action], {"review": [item]}) == []
            old = {"type": "resolve_item", "item": item["id"]}
            assert resolution_of(item, {"log": [{"edits": [old]}, {"edit": action}]}) is None


@pytest.mark.parametrize("i", [1247, 1250, 1295, 1304, 1351, 1353])
def test_local_disturbance_is_covered_even_with_close_neighbours(i, tmp_path):
    result = plate(i, 15259431+i, tmp_path)
    assert not result["silent"], result
    assert result["identity"] == ["identity:" + result["target"]], result


@pytest.mark.parametrize("j", [30, 33, 34, 35, 43, 523, 734, 1015, 1363, 2007])
def test_brief_changes_and_the_offered_fit_against_event_labels(j, tmp_path):
    result = pulse_case(j, 98275164 + 1750 + j, tmp_path)
    for check in (result, result.get("refit", {})):
        assert not check.get("silent"), check


def test_a_short_step_can_land_directly_on_the_next_peak():
    rng = np.random.default_rng(5719)
    bands = {b: (10**(x-.05), 10**(x+.05)) for b, x in zip(["A8", "A10"], [3., 3.15])}
    # A short pulse from a very abundant neighbour can dominate a weak band.
    ref = {b: [*band, .014, 0., 0., q] for (b, band), q in zip(bands.items(), [.08, .92])}
    for duration in (.03, .05, .12):
        for at in (0., .117, .37, .66, 1.-duration):
            source = rng.random(3000) < .92
            moved = np.zeros(len(source), bool)
            start = round(len(source)*at)
            moved[start:start+round(len(source)*duration)] = True
            signal = rng.normal(3.+.15*(source.astype(float)-moved), .014)
            check = gating.well_dye_shift(signal, bands, reference=ref)
            inside = np.abs(signal-3.) < .05
            assert "A8" in check["uncertain"], (duration, at, check)
            assert check["foreign"]["A8"] == pytest.approx(source[inside].mean(), abs=.06)


def test_a_run_can_remove_the_dominant_peak_without_moving_either_observed_centre():
    rng = np.random.default_rng(314217)
    ref = {"B7": [10**2.94, 10**3.06, .022, 0., 0., .20],
           "B8": [10**3.09, 10**3.21, .022, 0., 0., .80]}
    for start in (12, 145, 263):
        high = rng.random(345) < .80
        high[start:start+22] = True
        displaced = np.zeros(len(high), bool)
        displaced[start:start+22] = True
        y = rng.normal(3. + .15*(high & ~displaced), .022)
        check = gating.well_dye_shift(y, {b: r[:2] for b, r in ref.items()}, reference=ref)
        assert "B7" in check["uncertain"]
        assert abs(check["foreign"]["B7"] - high[abs(y-3.) < .06].mean()) < .07


def test_reporter_modes_need_a_resolved_neighbour():
    rng = np.random.default_rng(457)
    ref = {"A8": [10**2.95, 10**3.05, .014, 0., 0., .5],
           "A10": [10**3.10, 10**3.20, .014, 0., 0., .5]}
    for fraction in [.22, .32, .42]:
        origin = np.repeat([0, 1], 400)
        signal = rng.normal(3.+.15*origin, .014)
        order = rng.permutation(len(signal))
        reporter = 10**rng.normal(2.+origin, .08)
        k = int(400*fraction)
        reporter[:k] *= 10

        def check():
            return gating.well_dye_shift(signal[order], {b: r[:2] for b, r in ref.items()},
                                         reference=ref, reporter=reporter[order])

        out = check()
        assert out["uncertain"] == ["A8"]
        assert out["foreign"]["A8"] == pytest.approx(fraction, abs=.02)
        assert out["loss"]["A10"] >= fraction/(1+fraction)-.01
        # A second reporter signal on both beads is a population issue.
        reporter[400:400+k] *= 10
        assert not check()["uncertain"]


@pytest.mark.parametrize("seed,profile,well,codes,weights,cycles,duty,gain", [
    (731632955, "lin18", "A6", ["B7", "B8"], (.4253, 1.4756), 11, .11478, .69137),
    (731688563, "lin24", "A4", ["A8", "A10"], (.4108, .9994), 15, .06290, .75602),
    (731692535, "lin18", "A5", ["A8", "A10"], (.4387, 1.2617), 6, .05861, .73224),
])
def test_repeated_pulses_can_overfill_a_sparse_band(tmp_path, seed, profile, well, codes, weights, cycles, duty, gain):
    # Only classification changes. One pulse may contain a single usable event.
    names = ["IL-2", "IL-4"] if codes[0] == "B7" else ["IL-6", "IL-10"]
    levels = [460, 715] if codes[0] == "B7" else [528, 650]
    panel = panels.validate(dict(name="Pair", top_confirmed=True, standards=dict(levels=8, step=4),
                                 beads=[dict(id=b, size=b[0], analyte=a, top=10000) for b, a in zip(codes, names)]))
    design = dict(simulate.DEMO_DESIGN, panel=panel, donors=["X", "Y"], groups=["LPS"], dilutions=[2],
                  concentrations={a: {"LPS": c} for a, c in zip(names, levels)}, donor_sd_log10=.113,
                  bead_weights=dict(zip(codes, weights)), beads_per_analyte=(93, 183) if codes[0] == "B7" else (90, 180),
                  doublet_fraction=.09 if profile == "lin24" else .06, debris_fraction=.14 if profile == "lin24" else .08)
    roles = simulate.INSTRUMENTS[profile]["roles"]
    write = simulate._fcs.write_fcs

    def pulses(path, data, channels, kw, **opts):
        if kw["$WELLID"] == well:
            t = data[:, simulate.INSTRUMENTS[profile]["channels"].index(roles["t"])]
            moved = ((t - t.min()) / np.ptp(t) * cycles) % 1 < duty
            for key in ("cls", "cls_h"):
                if key in roles:
                    data[moved, simulate.INSTRUMENTS[profile]["channels"].index(roles[key])] *= gain
        return write(path, data, channels, kw, **opts)

    with patch.object(simulate._fcs, "write_fcs", pulses):
        _, truth = simulate.make_plate(design, profile, seed, [], folder=tmp_path)
    state, provider = importer.open_folder(tmp_path)
    engine = analysis.Engine(provider, strict=True, n_boot=0)
    result = engine.compute(state)
    expected = next(b["n_core"] for b in truth["beads"] if (b["well"], b["bead"]) == (well, codes[0]))
    actual = next(r for r in result["signals"]["rows"] if tuple(r[:2]) == (well, codes[0]))
    assert actual[result["signals"]["columns"].index("n")] > 1.2 * expected
    review = next(it for it in result["review"] if it["id"] == "identity:" + well)
    assert codes[0] in review["beads"]
    assert not _score(engine, state, result, truth, dict(target=well, codes=codes))["silent"]


if __name__ == "__main__":
    first, count, workers = map(int, sys.argv[1:])
    with ProcessPoolExecutor(workers) as pool:
        for result in pool.map(study, ((i, first+i) for i in range(count))):
            print(json.dumps(result), flush=True)
