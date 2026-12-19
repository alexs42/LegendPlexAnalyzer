"""The model check: the simulated cases, the scoring, the intervals, the arms and the stored results."""
import json

import pytest

from legendplex_analyzer.assistant import check as K
from legendplex_analyzer.assistant.providers import Options
from legendplex_analyzer.assistant.providers.base import Provider


@pytest.fixture(scope="module")
def fixed():
    return K.build_cases()


def _fingerprint(cases):
    return [(c.id, round(float(sum(c.events[w]["fsc"].sum() for w in c.events)), 3)) for c in cases]


def test_fixed_set_composition(fixed):
    assert len(fixed) == 24
    assert sum(c.defect for c in fixed) == 12 and sum(not c.defect for c in fixed) == 12
    assert sum(c.visible_only for c in fixed) == 3
    assert len({c.id for c in fixed}) == 24
    tasks = {c.task for c in fixed}
    assert tasks == {"gates_well", "gates_sheet", "curve"}


def test_sets_are_deterministic_and_fresh_sets_differ(fixed):
    again = K.build_cases()
    assert _fingerprint(again) == _fingerprint(fixed)
    fresh = K.build_cases(seed=7)
    assert len(fresh) == 24 and _fingerprint(fresh) != _fingerprint(fixed)
    assert _fingerprint(K.build_cases(seed=7)) == _fingerprint(fresh)


def _f(**kw):
    base = {"target": "", "well": "", "size": "", "bead": "", "verdict": "ok", "kind": "none", "what": "",
            "evidence": ""}
    return {**base, **kw}


def test_scoring_requires_the_right_place_and_kind(fixed):
    g08 = next(c for c in fixed if c.id == "G08")       # oval A beside its cluster
    assert K.score_case(g08, {"findings": [_f(size="A", verdict="problem", kind="oval_off_core")]}) == "found"
    assert K.score_case(g08, {"findings": [_f(target="well C5, oval A", verdict="check", kind="oval_off_core")]}) == "found"
    assert K.score_case(g08, {"findings": [_f(size="B", verdict="problem", kind="oval_off_core")]}) == "wrong"
    assert K.score_case(g08, {"findings": [_f(size="A", verdict="problem", kind="band_off_peak")]}) == "wrong"
    assert K.score_case(g08, {"findings": [_f(size="A", verdict="cannot_tell", kind="oval_off_core")]}) == "abstained"
    assert K.score_case(g08, {"findings": [_f(size="A")]}) == "missed"
    assert K.score_case(g08, None) == "invalid"
    g01 = next(c for c in fixed if c.id == "G01")
    assert K.score_case(g01, {"findings": [_f(size="A")]}) == "clean"
    assert K.score_case(g01, {"findings": [_f(size="A", verdict="check", kind="other")]}) == "false_alarm"
    s02 = next(c for c in fixed if c.id == "S02")
    assert K.score_case(s02, {"findings": [_f(well=s02.well, verdict="problem", kind="cluster_displaced")]}) == "found"
    assert K.score_case(s02, {"findings": [_f(well="A1", verdict="problem", kind="cluster_displaced")]}) == "wrong"
    g14 = next(c for c in fixed if c.id == "G14")
    assert K.score_case(g14, {"findings": [_f(verdict="cannot_tell", kind="picture_inadequate")]}) == "found"


def test_wilson_interval():
    lo, hi = K.wilson(10, 12)
    assert lo == pytest.approx(0.552, abs=0.002) and hi == pytest.approx(0.953, abs=0.002)
    assert K.wilson(0, 0) == (None, None)
    assert K.wilson(0, 12)[0] == 0.0


def test_summary_counts_denominators_and_verdicts(fixed):
    outcomes = {c.id: ["found" if c.defect else "clean"] for c in fixed}
    s = K.summarise(fixed, outcomes, [1.0, 2.0, 3.0], [0.0])
    assert (s["found"], s["defects"], s["false_alarms"], s["clean"]) == (12, 12, 0, 12)
    assert s["visible_only_found"] == 3 and s["verdict"] == "can screen gates"
    assert "12 of 12 defects found" in K.describe(s)
    outcomes = {c.id: ["missed" if c.defect else "false_alarm"] for c in fixed}
    s = K.summarise(fixed, outcomes, [], [])
    assert s["verdict"] == "not reliable" and s["sensitivity"] == 0.0
    outcomes = {c.id: ["invalid"] for c in fixed}
    s = K.summarise(fixed, outcomes, [], [])
    assert s["found"] == 0 and s["invalid"] == 24 and s["specificity"] is None


class Oracle(Provider):
    name = "openai_compatible"

    def location(self):
        return "network"

    def parallel(self):
        return 4


def test_run_check_with_an_oracle(monkeypatch, tmp_path, fixed):
    """An answer that always names the true defect scores 12 of 12; the control follows the facts."""
    def fake_exchange(provider, task, args, view, options, **kw):
        case = view.handle.case
        if case.defect:
            f = _f(well=case.well or "", size=case.size or "", bead=case.bead or "", verdict="problem",
                   kind=case.kinds[0])
        else:
            f = _f()
        return {"valid": True, "answer": {"findings": [f]}, "seconds": 0.1, "usage": {"cost_usd": 0.0},
                "model": "oracle", "thinking_used": "off"}

    monkeypatch.setattr(K, "exchange", fake_exchange)
    small = [c for c in fixed if c.id in ("G01", "G08", "C01", "C05")]
    res = K.run_check(Oracle(), Options(), arms=("rules", "images", "swapped"), cases=small, store=tmp_path)
    assert res["summary"]["images"]["found"] == 2 and res["summary"]["images"]["false_alarms"] == 0
    assert res["summary"]["swapped"]["follows_facts"] == 4
    assert res["summary"]["images"]["verdict"] == "too few cases for a verdict"
    stored = K.stored_results(tmp_path)
    assert stored and stored[0]["model"] == "oracle"
    text = json.dumps(res)
    assert "prompt_versions" in text and res["set"] == "fixed"


def test_rules_arm_finds_what_the_numbers_show(fixed):
    outcomes = {c.id: K.score_case(c, K.rules_answer(c)) for c in fixed}
    assert outcomes["G15"] == "found"      # two reporter populations show in the minority share
    assert outcomes["S02"] == "found"      # the displaced well has few events in its ovals
    assert outcomes["G11"] == "missed"     # two clusters in one oval: invisible in the numbers
    assert outcomes["G01"] == "clean"


def test_summary_names_failed_case_without_server_details(monkeypatch, tmp_path, fixed):
    def reject(*args, **kwargs):
        raise K.ProviderError("The model server rejected the request.", "bad_request", "private response")

    monkeypatch.setattr(K, "exchange", reject)
    case = next(c for c in fixed if c.id == "S02")
    K.run_check(Oracle(), Options(), arms=("facts",), cases=[case], store=tmp_path)
    summary = K.stored_results(tmp_path)[0]["summary"]["facts"]
    assert summary["failed_requests"] == 1 and "rejected" in summary["text"] and "S02" in summary["text"]
    assert "private response" not in json.dumps(summary)
