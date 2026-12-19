"""Binary frames of events decode to exactly the arrays that were encoded."""
from __future__ import annotations

import struct

import numpy as np
import pytest

from legendplex_analyzer.server import events as ev


def _events(n, seed):
    rng = np.random.default_rng(seed)
    return {f: rng.normal(1e5, 2e4, n).astype("f4") for f in ev.EVENT_FIELDS}


def test_event_frame_round_trip_and_alignment():
    data = {"A1": _events(1001, 1), "C4": _events(7, 2), "H12": _events(0, 3)}
    buf = ev.events_frame_from_arrays(data, n_total={"A1": 6000, "C4": 7, "H12": 0})
    (h,) = struct.unpack_from("<I", buf, 0)
    assert h % 4 == 0
    header, out = ev.decode_events(buf)
    assert header["fields"] == ev.EVENT_FIELDS and header["dtype"] == "f4" and header["kind"] == "events"
    assert [w["well"] for w in header["wells"]] == ["A1", "C4", "H12"]
    assert header["wells"][0]["n_total"] == 6000
    for w, arrays in data.items():
        for f in ev.EVENT_FIELDS:
            np.testing.assert_array_equal(out[w][f], arrays[f])
    assert all(w["offset"] % 4 == 0 for w in header["wells"])
    # the layout described in the module documentation: plane k of a well at 4 + H + offset + k * n * 4
    w = header["wells"][1]
    k = ev.EVENT_FIELDS.index("rep")
    start = 4 + h + w["offset"] + k * w["n"] * 4
    np.testing.assert_array_equal(np.frombuffer(buf, "<f4", w["n"], start), data["C4"]["rep"])


def test_event_frame_from_header_and_planes_is_checked():
    fields = ["fsc", "ssc"]
    planes = [np.arange(3, dtype="f4"), np.arange(3, 6, dtype="f4")]
    header = {"fields": fields, "wells": [{"well": "B2", "n": 3, "offset": 0}]}
    head, out = ev.decode_events(ev.events_frame(header, planes))
    np.testing.assert_array_equal(out["B2"]["ssc"], planes[1])
    with pytest.raises(ValueError):
        ev.events_frame({"fields": fields, "wells": [{"well": "B2", "n": 4, "offset": 0}]}, planes)
    with pytest.raises(ValueError):
        ev.events_frame({"fields": fields, "wells": [{"well": "B2", "n": 3, "offset": 8}]}, planes)


def test_missing_fields_are_sent_as_nan():
    header, out = ev.decode_events(ev.events_frame_from_arrays({"B2": {"fsc": np.ones(3), "ssc": np.ones(3)}}))
    assert np.isnan(out["B2"]["t"]).all() and len(out["B2"]["t"]) == 3


def test_only_event_planes_use_the_binary_image_transport():
    from legendplex_analyzer.engine.analysis import Engine
    from legendplex_analyzer.server import backend, events

    for interface in (Engine, backend.Backend, events):
        assert not [name for name in dir(interface) if "thumb" in name]
