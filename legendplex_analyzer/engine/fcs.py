"""Reading and writing flow cytometry event files.

Events are read as they were recorded. Values stored with logarithmic amplification (keyword $PnE) are
converted to linear values; gains ($PnG) are recorded but not applied; no compensation is applied. Files are
opened read-only and never modified. One CSV file of events per well is also accepted, with one column per
channel and the channel names in the first row.

The writer produces FCS 3.1 files and is used by the simulator.
"""
from __future__ import annotations

import datetime as _dt
import hashlib
import re
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

ROWS = "ABCDEFGH"


# --------------------------------------------------------------------------------------------------
# Data classes
# --------------------------------------------------------------------------------------------------
@dataclass
class Channel:
    """One recorded parameter of a file."""

    index: int
    name: str
    stain: str = ""
    range: float = 0.0          # largest value the instrument can record, in linear units
    decades: float = 0.0        # logarithmic amplification: number of decades (0 means linear)
    log_zero: float = 0.0
    gain: str = ""
    voltage: str = ""

    def to_dict(self) -> dict:
        return {"index": self.index, "name": self.name, "stain": self.stain, "range": self.range,
                "decades": self.decades, "log_zero": self.log_zero, "gain": self.gain, "voltage": self.voltage}


@dataclass
class EventFile:
    """One file of events with its keywords and, once read, its data in linear units."""

    path: str
    name: str
    sha256: str
    version: str
    n_events: int
    channels: list[Channel]
    keywords: dict[str, str]
    timestep: float | None = None
    datasets: int = 1
    notes: list[str] = field(default_factory=list)
    data: np.ndarray | None = None     # float32, events x channels, linear values

    def channel_names(self) -> list[str]:
        return [c.name for c in self.channels]

    def column(self, name: str) -> np.ndarray:
        """Values of one channel (float32)."""
        names = self.channel_names()
        if name not in names:
            raise KeyError(f"The file {self.name} has no channel named {name}.")
        return self.data[:, names.index(name)]


# --------------------------------------------------------------------------------------------------
# Wells and labels
# --------------------------------------------------------------------------------------------------
_WELL_FULL = re.compile(r"^\s*([A-Ha-h])[\s_-]?0?([1-9]|1[0-2])\s*$")
_WELL_TOKEN = re.compile(r"(?<![A-Za-z0-9])([A-Ha-h])([\s_-]?)(0?)([1-9]|1[0-2])(?![0-9])")


def normalize_well(text: str | None) -> str | None:
    """Return a well name such as "C7" from forms such as "C7", "c07", "C_07" or "C-7"; otherwise None."""
    if text is None:
        return None
    m = _WELL_FULL.match(str(text))
    if not m:
        return None
    return f"{m.group(1).upper()}{int(m.group(2))}"


def well_from_keywords(keywords: dict[str, str]) -> tuple[str | None, str]:
    """Well named by the keywords of a file, and the keyword that named it."""
    for key, label in (("wellid", "$WELLID"), ("well id", "WELL ID"), ("well_id", "WELL_ID"), ("well", "WELL"),
                       ("tube name", "TUBE NAME"), ("smno", "$SMNO"), ("sample id", "SAMPLE ID")):
        if key in keywords:
            w = normalize_well(keywords[key])
            if w:
                return w, f"keyword {label}"
    return None, ""


_STD_TOKEN = re.compile(r"(?<![A-Za-z0-9])[Cc]([0-9])(?=$|[\s_.\-(]|dup|[abd](?![A-Za-z0-9]))")


def standard_tokens_in(stems: list[str]) -> bool:
    """Whether the file names of a plate name standards C0 to C7 (a C0, or C1 to C7 with replicates), so that a token
    such as C3 is a standard level and not row C of the plate."""
    found = [int(m.group(1)) for st in stems for m in _STD_TOKEN.finditer(st)]
    if 0 in found:
        return True
    levels = set(found)
    return len(levels) >= 4 and len(found) >= len(levels) + 2


def well_from_filename(stem: str, standard_tokens: bool = False) -> tuple[str | None, str]:
    """Well named by a file name. A zero-padded form (A01) is preferred; several different candidates are ambiguous.
    With `standard_tokens`, a short token C1 to C9 names a standard level and is not read as a well."""
    cands = []
    for m in _WELL_TOKEN.finditer(stem):
        well = f"{m.group(1).upper()}{int(m.group(4))}"
        padded = bool(m.group(3)) or len(m.group(4)) == 2 or bool(m.group(2))
        if standard_tokens and m.group(1).upper() == "C" and not m.group(3) and len(m.group(4)) == 1 and not m.group(2):
            continue
        cands.append((well, padded, m.start()))
    if not cands:
        return None, "no well name in the file name"
    padded = sorted({c[0] for c in cands if c[1]})
    if len(padded) == 1:
        return padded[0], "file name"
    distinct = sorted({c[0] for c in cands})
    if len(distinct) == 1:
        return distinct[0], "file name"
    return None, "the file name contains several possible well names (" + ", ".join(distinct) + ")"


def label_from_keywords(keywords: dict[str, str], stem: str) -> str:
    """The sample description recorded with a file: the tube or sample name, otherwise the file name."""
    for key in ("tube name", "smno", "sample id", "src", "sample name"):
        v = str(keywords.get(key, "")).strip()
        if v and not normalize_well(v):
            return v
    return stem


def acquisition_time(keywords: dict[str, str]) -> _dt.datetime | None:
    """Start of the acquisition from $DATE and $BTIM, when both are present and readable."""
    date = str(keywords.get("date", "")).strip()
    btim = str(keywords.get("btim", "")).strip()
    if not date or not btim:
        return None
    d = None
    for fmt in ("%d-%b-%Y", "%d-%b-%y", "%Y-%m-%d", "%d/%m/%Y", "%m/%d/%Y", "%d.%m.%Y", "%Y/%m/%d"):
        try:
            d = _dt.datetime.strptime(date, fmt).date()
            break
        except ValueError:
            continue
    if d is None:
        return None
    m = re.match(r"^(\d{1,2}):(\d{2})(?::(\d{2}))?(?:[.:](\d+))?", btim)
    if not m:
        return None
    h, mi, s = int(m.group(1)), int(m.group(2)), int(m.group(3) or 0)
    frac = m.group(4)
    micro = 0
    if frac:
        micro = int(round(float("0." + frac) * 1e6)) if len(frac) > 2 else int(int(frac) / 60 * 1e6)
    try:
        return _dt.datetime(d.year, d.month, d.day, h, mi, s, min(micro, 999999))
    except ValueError:
        return None


# --------------------------------------------------------------------------------------------------
# Reading
# --------------------------------------------------------------------------------------------------
def sha256(path: str | Path, chunk: int = 1 << 20) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(chunk), b""):
            h.update(block)
    return h.hexdigest()


def _float(v, default=0.0) -> float:
    try:
        return float(str(v).strip())
    except (TypeError, ValueError):
        return default


MAX_CHANNELS = 200
MAX_EVENTS = 20_000_000
MAX_TEXT_BYTES = 4_000_000
MAX_FILE_BYTES = 4 * 2 ** 30


def _read_bytes(path: Path) -> bytes:
    """The bytes of an event file, read once: the checksum and the analysis both use exactly these."""
    size = path.stat().st_size
    if size > MAX_FILE_BYTES:
        raise ValueError(f"{path.name} is {size / 2 ** 30:.1f} GiB; files larger than {MAX_FILE_BYTES / 2 ** 30:.0f} GiB are not read.")
    return path.read_bytes()


def _precheck(name: str, data: bytes) -> None:
    """Bounds checked from the header and the text segment before the data are decoded: at most MAX_CHANNELS channels
    and MAX_EVENTS events, and a data segment that lies inside the file and is large enough for the declared events."""
    size = len(data)
    head = data[:58]
    if len(head) < 58:
        raise ValueError(f"{name} is too short to be an FCS file.")

    def off(a, b):
        t = head[a:b].decode("ascii", "replace").strip()
        return int(t) if t.isdigit() else 0
    t0, t1, d0, d1 = off(10, 18), off(18, 26), off(26, 34), off(34, 42)
    if not (0 < t0 < t1 < size) or t1 - t0 > MAX_TEXT_BYTES:
        raise ValueError(f"{name}: the text segment of the file lies outside the file or is implausibly large.")
    raw = data[t0:t1 + 1]
    path = Path(name)
    if not raw:
        raise ValueError(f"{path.name}: the text segment of the file is empty.")
    delim = raw[:1]
    words = raw[1:].replace(delim + delim, b"\x00").split(delim)
    kw = {}
    for k, v in zip(words[0::2], words[1::2]):
        kw[k.replace(b"\x00", delim).decode("latin-1").strip().upper().lstrip("$")] = v.replace(b"\x00", delim).decode("latin-1").strip()

    def num(key, default=0):
        try:
            return int(float(kw.get(key, default)))
        except ValueError:
            raise ValueError(f"{path.name}: the keyword ${key} is not a number.") from None
    n_par, n_tot = num("PAR"), num("TOT")
    if not 0 < n_par <= MAX_CHANNELS:
        raise ValueError(f"{path.name} declares {n_par} channels; at most {MAX_CHANNELS} are read.")
    if not 0 <= n_tot <= MAX_EVENTS:
        raise ValueError(f"{path.name} declares {n_tot:,} events; at most {MAX_EVENTS:,} are read.")
    if not d0 and not d1:
        d0, d1 = num("BEGINDATA"), num("ENDDATA")
    bits = 0
    for i in range(1, n_par + 1):
        b = kw.get(f"P{i}B", "")
        try:
            bits += int(float(b))
        except ValueError:
            bits = 0  # variable widths: only the position of the data segment can be checked
            break
    need = n_tot * bits // 8
    if d1 >= size or d0 > d1 + 1 or (n_tot and d1 - d0 + 1 < need):
        raise ValueError(f"{path.name}: the data segment declared in the file does not fit the file ({size:,} bytes) or "
                         f"is too small for {n_tot:,} events.")


def read_fcs(path: str | Path, with_data: bool = True) -> EventFile:
    """Read an FCS 2.0, 3.0 or 3.1 file. Raises ValueError with a plain message when the file cannot be used."""
    import flowio

    import io

    path = Path(path)
    data = _read_bytes(path)
    digest = hashlib.sha256(data).hexdigest()
    version = data[:6].decode("ascii", "replace")
    if not version.startswith("FCS"):
        raise ValueError(f"{path.name} is not a flow cytometry standard (FCS) file.")
    if version.startswith("FCS3.2"):
        raise ValueError(f"{path.name} is an FCS 3.2 file; this version of the format has not been tested and is not read.")
    _precheck(path.name, data)
    try:
        # the same bytes that were checked and hashed are decoded; the file is not read a second time
        fd = flowio.FlowData(io.BytesIO(data), ignore_offset_error=True)
    except Exception as exc:  # flowio raises several exception types for malformed files
        raise ValueError(f"{path.name} could not be read as an FCS file: {exc}") from exc
    text = {str(k).lower().lstrip("$"): str(v) for k, v in fd.text.items()}
    n_par = int(_float(text.get("par", fd.channel_count)))
    notes: list[str] = []
    channels: list[Channel] = []
    seen: dict[str, int] = {}
    for i in range(1, n_par + 1):
        name = text.get(f"p{i}n", f"P{i}").strip() or f"P{i}"
        if name in seen:
            seen[name] += 1
            new = f"{name} ({seen[name]})"
            notes.append(f"Two channels are named {name}; the second is called {new} here.")
            name = new
        else:
            seen[name] = 1
        pne = text.get(f"p{i}e", "0,0")
        parts = [p for p in re.split(r"[,\s]+", pne.strip()) if p]
        decades = _float(parts[0]) if parts else 0.0
        log0 = _float(parts[1]) if len(parts) > 1 else 0.0
        rng = _float(text.get(f"p{i}r", 0.0))
        if decades > 0:
            if log0 <= 0:
                log0 = 1.0
            lin_range = log0 * 10 ** decades
        else:
            lin_range = rng
        channels.append(Channel(index=i - 1, name=name, stain=text.get(f"p{i}s", "").strip(), range=float(lin_range),
                                decades=float(decades), log_zero=float(log0 if decades > 0 else 0.0),
                                gain=text.get(f"p{i}g", "").strip(), voltage=text.get(f"p{i}v", "").strip()))
    nextdata = int(_float(text.get("nextdata", 0)))
    datasets = 1
    if nextdata:
        datasets = 2
        notes.append("The file contains more than one data set; only the first is read.")
    timestep = _float(text.get("timestep", 0.0)) or None
    ev = EventFile(path=str(path), name=path.name, sha256=digest, version=version.strip(),
                   n_events=int(_float(text.get("tot", 0))), channels=channels, keywords=text, timestep=timestep,
                   datasets=datasets, notes=notes)
    if with_data:
        raw = np.asarray(fd.as_array(preprocess=False), dtype=np.float64)
        if raw.ndim != 2 or raw.shape[1] != n_par:
            raw = raw.reshape(-1, n_par)
        for c in channels:
            if c.decades > 0:
                r = _float(text.get(f"p{c.index + 1}r", 0.0)) or 1024.0
                raw[:, c.index] = c.log_zero * np.power(10.0, c.decades * raw[:, c.index] / r)
        bad = ~np.isfinite(raw).all(axis=1)
        if bad.any():
            notes.append(f"{int(bad.sum())} events with values that are not finite numbers were left out.")
            raw = raw[~bad]
        if ev.n_events and len(raw) != ev.n_events:
            notes.append(f"The file states {ev.n_events} events ($TOT) but holds {len(raw)}; the events present are used.")
        ev.n_events = int(len(raw))
        ev.data = raw.astype(np.float32)
    return ev


def read_csv_events(path: str | Path) -> EventFile:
    """Read one CSV file of events: one column per channel, channel names in the first row."""
    import pandas as pd

    import io

    path = Path(path)
    data = _read_bytes(path)
    df = pd.read_csv(io.BytesIO(data))
    df = df.apply(pd.to_numeric, errors="coerce")
    df = df.dropna(axis=1, how="all")
    arr = df.to_numpy(dtype=np.float64)
    keep = np.isfinite(arr).all(axis=1)
    notes = ["CSV files do not record the range or the amplification of their channels; the values are used as given."]
    if (~keep).any():
        notes.append(f"{int((~keep).sum())} rows with missing values were left out.")
    arr = arr[keep]
    # the range of the instrument is not recorded in a CSV file: it is left unknown (0)
    chans = [Channel(index=i, name=str(n), range=0.0) for i, n in enumerate(df.columns)]
    return EventFile(path=str(path), name=path.name, sha256=hashlib.sha256(data).hexdigest(), version="CSV", n_events=int(len(arr)),
                     channels=chans, keywords={}, timestep=None, notes=notes, data=arr.astype(np.float32))


def read_events(path: str | Path, with_data: bool = True) -> EventFile:
    p = Path(path)
    if p.suffix.lower() == ".csv":
        return read_csv_events(p)
    return read_fcs(p, with_data=with_data)


# --------------------------------------------------------------------------------------------------
# Writing (used by the simulator)
# --------------------------------------------------------------------------------------------------
def write_fcs(path: str | Path, data: np.ndarray, channels: list[dict], keywords: dict[str, str] | None = None,
              datatype: str = "F") -> None:
    """Write an FCS 3.1 file in list mode.

    `channels` holds one dict per column with `name` and optionally `stain`, `range`, `decades`, `gain`, `voltage`.
    With datatype "F" the values are written as 32-bit floating point numbers; with "I" as 16-bit unsigned
    integers (channel numbers, for logarithmically amplified data).
    """
    data = np.asarray(data)
    n, p = data.shape
    if datatype == "F":
        body = np.ascontiguousarray(data, dtype="<f4").tobytes()
        bits = 32
    elif datatype == "I":
        body = np.ascontiguousarray(np.clip(np.rint(data), 0, 65535), dtype="<u2").tobytes()
        bits = 16
    else:
        raise ValueError("datatype must be 'F' or 'I'.")
    kw: dict[str, str] = {"$BYTEORD": "1,2,3,4", "$DATATYPE": datatype, "$MODE": "L", "$NEXTDATA": "0",
                          "$PAR": str(p), "$TOT": str(n), "$BEGINANALYSIS": "0", "$ENDANALYSIS": "0",
                          "$BEGINSTEXT": "0", "$ENDSTEXT": "0"}
    for i, ch in enumerate(channels, start=1):
        kw[f"$P{i}N"] = str(ch["name"])
        if ch.get("stain"):
            kw[f"$P{i}S"] = str(ch["stain"])
        kw[f"$P{i}B"] = str(bits)
        kw[f"$P{i}R"] = str(int(ch.get("range", 262144)))
        kw[f"$P{i}E"] = f"{float(ch.get('decades', 0)):g},{float(ch.get('log_zero', 0)):g}"
        kw[f"$P{i}G"] = str(ch.get("gain", "1"))
        if ch.get("voltage"):
            kw[f"$P{i}V"] = str(ch["voltage"])
    for k, v in (keywords or {}).items():
        if v is None or str(v) == "":
            continue
        kw[k] = str(v)

    def text_segment(begin_data: int, end_data: int) -> bytes:
        items = dict(kw)
        items["$BEGINDATA"] = str(begin_data)
        items["$ENDDATA"] = str(end_data)
        parts = []
        for k, v in items.items():
            parts.append(k.replace("/", "//"))
            parts.append(str(v).replace("/", "//"))
        return ("/" + "/".join(parts) + "/").encode("utf-8")

    text_start = 256
    begin = end = 0
    for _ in range(6):
        seg = text_segment(begin, end)
        new_begin = text_start + len(seg)
        new_end = new_begin + len(body) - 1
        if (new_begin, new_end) == (begin, end):
            break
        begin, end = new_begin, new_end
    seg = text_segment(begin, end)
    text_end = text_start + len(seg) - 1

    def off(v: int) -> str:
        return f"{v:>8}" if v <= 99_999_999 else f"{0:>8}"

    header = ("FCS3.1    " + off(text_start) + off(text_end) + off(begin) + off(end) + off(0) + off(0)).encode("ascii")
    with open(path, "wb") as fh:
        fh.write(header.ljust(text_start, b" "))
        fh.write(seg)
        fh.write(body)
