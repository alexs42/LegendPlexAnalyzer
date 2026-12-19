"""Binary frames that carry events to the browser.

A frame is: the length of the header in bytes (unsigned 32-bit integer, little-endian); the header, a JSON
object encoded in UTF-8 and padded with spaces to a multiple of four bytes (the stated length includes the
padding); then the data, one block after another. Offsets in the header count bytes from the start of the data.
"""
from __future__ import annotations

import json
import struct

import numpy as np


def encode(header: dict, blocks: list[np.ndarray]) -> bytes:
    """Encode a header and a list of arrays (written in order, little-endian) as one frame."""
    head = json.dumps(header, separators=(",", ":"), allow_nan=False).encode("utf-8")
    head += b" " * ((-len(head)) % 4)
    parts = [struct.pack("<I", len(head)), head]
    for b in blocks:
        a = np.asarray(b)
        if a.dtype.kind == "f":
            a = a.astype("<f4", copy=False)
        parts.append(np.ascontiguousarray(a).tobytes())
    return b"".join(parts)


def decode(buf: bytes) -> tuple[dict, memoryview]:
    """Split a frame into its header and its data."""
    (n,) = struct.unpack_from("<I", buf, 0)
    header = json.loads(bytes(buf[4:4 + n]).decode("utf-8"))
    return header, memoryview(buf)[4 + n:]
