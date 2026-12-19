"""Binary frames that carry events from the server to the browser.

Plotting tens of thousands of events per well as JSON numbers would be slow, so the server sends them as raw
32-bit floating-point numbers. A frame is encoded by the engine's ``frames.encode`` and laid out as follows (all
numbers little-endian):

=========================  =================================================================================
bytes 0 to 3               length H of the header, as an unsigned 32-bit integer
bytes 4 to 4 + H           header: UTF-8 JSON, padded with spaces so that H is a multiple of 4
bytes 4 + H to the end     data section
=========================  =================================================================================

Events. The header is::

    {"kind": "events", "dtype": "f4", "fields": ["fsc", "ssc", "cls", "rep", "t", "gate", "bead"],
     "wells": [{"well": "C4", "n": 6000, "n_total": 6120, "offset": 0}, ...], "beads": [...], "classes": [...]}

For every well the data section holds one plane of ``n`` values per field, in the order of ``fields``
(well-major order). ``offset`` is the position of the well's first plane in bytes from the start of the data
section, so that in JavaScript the plane of field ``k`` is::

    new Float32Array(buffer, 4 + H + offset + k * n * 4, n)

The data section starts at a multiple of 4 bytes and every plane is a multiple of 4 bytes long, so these views
are always aligned. ``n_total`` is the number of events of the well before any subsampling; ``gate`` is the size
class of an event (0 for A, -1 outside the ovals) and ``bead`` its index in ``beads`` (-1 for none).
"""
from __future__ import annotations

import struct
from typing import Any, Mapping, Sequence

import numpy as np

from ..engine.frames import encode

EVENT_FIELDS = ["fsc", "ssc", "cls", "rep", "t"]


def unpack_frame(buf: bytes | memoryview) -> tuple[dict, memoryview]:
    """Split a frame into its header and its data section."""
    import json
    mv = memoryview(buf)
    (h,) = struct.unpack_from("<I", mv, 0)
    return json.loads(bytes(mv[4:4 + h]).decode("utf-8")), mv[4 + h:]


def events_frame(header: Mapping[str, Any], planes: Sequence[np.ndarray]) -> bytes:
    """Frame of events from a header that lists the wells with ``n`` and ``offset``, and the planes in order.

    This is the form in which the analysis engine returns events. The offsets are checked against the sizes of
    the planes, so that a frame never points outside its data.
    """
    head = dict(header)
    head.setdefault("kind", "events")
    head.setdefault("dtype", "f4")
    k = len(head.get("fields") or EVENT_FIELDS)
    offset = 0
    for w in head.get("wells") or []:
        if int(w["offset"]) != offset:
            raise ValueError("The offsets of the event planes do not match their sizes.")
        offset += 4 * int(w["n"]) * k
    planes = [np.ascontiguousarray(p, dtype="<f4") for p in planes]
    if offset != sum(p.nbytes for p in planes):
        raise ValueError("The event planes do not match the header.")
    return encode(head, planes)


def events_frame_from_arrays(events: Mapping[str, Mapping[str, Any]], fields: Sequence[str] = EVENT_FIELDS,
                             n_total: Mapping[str, int] | None = None) -> bytes:
    """Frame of events from a mapping well -> field -> array (a missing field is sent as NaN)."""
    fields = list(fields)
    wells, planes, offset = [], [], 0
    for well, ev in events.items():
        arrays = {f: np.asarray(v, dtype="<f4") for f, v in ev.items() if f in fields}
        n = max((len(a) for a in arrays.values()), default=0)
        entry = {"well": well, "n": int(n), "offset": offset}
        if n_total and well in n_total:
            entry["n_total"] = int(n_total[well])
        wells.append(entry)
        for f in fields:
            a = arrays.get(f)
            planes.append(a if a is not None and len(a) == n else np.full(n, np.nan, "<f4"))
        offset += 4 * n * len(fields)
    return events_frame({"fields": fields, "wells": wells}, planes)


def decode_events(buf: bytes | memoryview) -> tuple[dict, dict[str, dict[str, np.ndarray]]]:
    """Inverse of ``events_frame``: header and, for every well, a mapping field -> float32 array."""
    header, data = unpack_frame(buf)
    fields = header["fields"]
    out: dict[str, dict[str, np.ndarray]] = {}
    for w in header["wells"]:
        n, off = int(w["n"]), int(w["offset"])
        out[w["well"]] = {f: np.frombuffer(data, dtype="<f4", count=n, offset=off + k * n * 4)
                          for k, f in enumerate(fields)}
    return header, out
