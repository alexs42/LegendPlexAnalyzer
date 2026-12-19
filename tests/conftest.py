"""Shared fixtures for the tests of the analysis engine.

Simulated plates are written to pytest's temporary directory, never into the application folder.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

os.environ.setdefault("PYTHONDONTWRITEBYTECODE", "1")
for var in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS"):
    os.environ.setdefault(var, "1")
sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest  # noqa: E402

from legendplex_analyzer.engine import analysis, importer, simulate  # noqa: E402


@pytest.fixture(scope="session")
def demo_folder(tmp_path_factory):
    folder = tmp_path_factory.mktemp("demo")
    files, truth = simulate.make_plate(simulate.DEMO_DESIGN, "lin20", 1, None, folder=folder)
    return folder, truth


@pytest.fixture(scope="session")
def demo(demo_folder):
    """The demonstration plate opened and analysed once: (state, engine, analysis, truth)."""
    folder, truth = demo_folder
    state, provider = importer.open_folder(folder)
    eng = analysis.Engine(provider, strict=True)
    return state, eng, eng.compute(state), truth


@pytest.fixture(scope="session")
def plate_factory(tmp_path_factory):
    """Simulate, open and analyse a plate: plate_factory(instrument, seed, defects) -> (state, engine, analysis, truth)."""
    cache = {}

    def make(instrument="lin20", seed=1, defects=(), n_boot=1000):
        key = (instrument, seed, repr(defects), n_boot)
        if key not in cache:
            folder = tmp_path_factory.mktemp(f"{instrument}_{seed}")
            _files, truth = simulate.make_plate(simulate.DEMO_DESIGN, instrument, seed, list(defects) if defects is not None else None, folder=folder)
            state, provider = importer.open_folder(folder)
            eng = analysis.Engine(provider, n_boot=n_boot, strict=True)
            cache[key] = (state, eng, eng.compute(state), truth)
        return cache[key]

    return make


def table(an: dict, part: str, *keys) -> dict:
    """Rows of a column table of the analysis, keyed by the named columns."""
    cols = an[part]["columns"]
    out = {}
    for row in an[part]["rows"]:
        r = dict(zip(cols, row))
        out[tuple(r[k] for k in keys) if len(keys) > 1 else r[keys[0]]] = r
    return out
