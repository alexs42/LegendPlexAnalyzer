"""Opening a folder of event files.

`open_folder` reads every file once (in parallel), finds the well of each file, sets aside files that are not
wells of the plate (setup beads, wash, compensation, unlabelled files, repeated acquisitions) with the reason,
proposes the channels, suggests a plate map from the sample labels, and applies a plate map and a panel found in
the folder (`layout.csv` or `.xlsx`, `panel.yaml`). When a panel is known, the automatic gates are derived.

`EventsProvider` keeps, for every file, the channels that the analysis needs in memory and reads them again only
when the choice of channels changes. Raw files are opened read-only.
"""
from __future__ import annotations

import hashlib
import re
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np

from . import channels as _channels, fcs as _fcs, panels as _panels, plate as _plate, session as _session

ROLE_KEYS = {"fsc": "fsc", "ssc": "ssc", "classification": "cls", "reporter": "rep", "time": "t",
             "classification_height": "cls_h", "fsc_height": "fsc_h"}
_NOT_WELL = re.compile(r"\b(setup|set[- ]up|wash|rinse|clean(ing)?|comp(ensation)?|unstained|bleach|cst|calibration beads|"
                       r"qc beads|daily qc|shutdown|startup)\b", re.I)
_LAYOUT_NAMES = re.compile(r"(layout|plate[ _-]?map|platemap)", re.I)
_PANEL_NAMES = re.compile(r"panel", re.I)


def _workers(n: int) -> int:
    """Threads for reading files: the processors this process may use (reading is mostly waiting for the disk)."""
    import os

    try:
        avail = len(os.sched_getaffinity(0))
    except (AttributeError, OSError):
        avail = os.cpu_count() or 4
    return max(2, min(16, n, 2 * avail))


class EventsProvider:
    """Events of every file of a session, in memory, for the channels in use."""

    def __init__(self, paths: dict[str, str], preloaded: dict[str, _fcs.EventFile] | None = None):
        self.paths = dict(paths)
        self._files: dict[str, _fcs.EventFile] = dict(preloaded or {})
        self._data: dict[str, dict[str, np.ndarray]] = {}
        self._loaded: dict | None = None
        self._sha = {f: (ev.sha256 if ev is not None else "") for f, ev in self._files.items()}
        self.ranges: dict[str, float] = {}
        self.file_ranges: dict[str, dict[str, float]] = {}

    def _read(self, name: str) -> _fcs.EventFile:
        return _fcs.read_events(self.paths[name])

    def _store(self, name: str, ev: _fcs.EventFile) -> None:
        """Keep a file that was read; a file read again must carry the bytes that were checked the first time."""
        known = self._sha.get(name)
        if known and ev.sha256 != known:
            raise ValueError(f"{name} changed on disk after it was opened (its checksum differs); open the folder again.")
        self._files[name] = ev
        self._sha[name] = ev.sha256

    def read_all(self) -> dict[str, str]:
        """Read every file not yet in memory (in parallel). Returns {file: error message} for files that cannot be read."""
        errors: dict[str, str] = {}
        missing = [n for n in self.paths if n not in self._files or self._files[n] is None or self._files[n].data is None]

        def one(n):
            try:
                return self._read(n)
            except (ValueError, OSError) as exc:
                return exc
        if missing:
            with ThreadPoolExecutor(_workers(len(missing))) as ex:
                for n, ev in zip(missing, ex.map(one, missing)):
                    if isinstance(ev, Exception):
                        errors[n] = str(ev)
                    else:
                        self._store(n, ev)
        return errors

    def sha256(self, name: str) -> str:
        """The SHA-256 checksum of the bytes of a file as they were read for the analysis (the file is read if needed)."""
        if not self._sha.get(name):
            self._store(name, self._read(name))
        return self._sha[name]

    def ensure(self, chans: dict) -> None:
        """Make sure the arrays of the chosen channels are in memory."""
        want = {k: chans.get(k) for k in ROLE_KEYS}
        if self._loaded == want and self._data:
            return
        missing = [n for n in self.paths if n not in self._files or self._files[n] is None or self._files[n].data is None]
        if missing:
            with ThreadPoolExecutor(_workers(len(missing))) as ex:
                for n, ev in zip(missing, ex.map(self._read, missing)):
                    self._store(n, ev)
        data = {}
        ranges: dict[str, float] = {}
        file_ranges: dict[str, dict[str, float]] = {}
        for n, ev in self._files.items():
            names = ev.channel_names()
            d = {}
            fr = file_ranges.setdefault(n, {})
            for role, key in ROLE_KEYS.items():
                ch = want.get(role)
                if ch and ch in names:
                    d[key] = np.ascontiguousarray(ev.column(ch), dtype=np.float32)
                    rng = ev.channels[names.index(ch)].range
                    ranges[key] = max(ranges.get(key, 0.0), float(rng or 0.0))
                    fr[key] = float(rng or 0.0)
            if "t" in d and ev.timestep:
                d["t"] = (d["t"].astype(np.float64) * ev.timestep).astype(np.float32)
            d["n"] = int(ev.n_events)
            data[n] = d
        self._data = data
        self.ranges = ranges
        self.file_ranges = file_ranges
        self._loaded = want
        # keep only the needed columns in memory
        for ev in self._files.values():
            ev.data = None

    def arrays(self, name: str) -> dict[str, np.ndarray]:
        return self._data.get(name, {})

    def names(self) -> list[str]:
        return list(self.paths)

    def key(self) -> str:
        h = hashlib.sha1()
        for n in sorted(self.paths):
            h.update(n.encode())
            h.update(self._sha.get(n, "").encode())
        h.update(repr(sorted((self._loaded or {}).items())).encode())
        return h.hexdigest()[:16]


def _is_events_csv(p: Path) -> bool:
    if _LAYOUT_NAMES.search(p.stem) or _PANEL_NAMES.search(p.stem) or p.stem.lower() in ("truth", "results"):
        return False
    try:
        with open(p, encoding="utf-8-sig") as f:
            head = f.readline().lower()
    except OSError:
        return False
    return "well" not in head and ("fsc" in head or "ssc" in head)


def list_event_files(folder: str | Path) -> list[Path]:
    folder = Path(folder)
    out = sorted([p for p in folder.iterdir() if p.is_file() and p.suffix.lower() == ".fcs"], key=lambda p: p.name.lower())
    out += sorted([p for p in folder.iterdir() if p.is_file() and p.suffix.lower() == ".csv" and _is_events_csv(p)],
                  key=lambda p: p.name.lower())
    return out


def _settings(ev: _fcs.EventFile) -> dict:
    """Acquisition settings of every channel of a file, so that any choice of channels can be compared between wells."""
    out = {c.name: {"gain": c.gain, "voltage": c.voltage, "decades": c.decades, "range": c.range} for c in ev.channels}
    out["$TIMESTEP"] = {"timestep": ev.timestep}
    return out


def open_files(paths: list[str | Path], name: str | None = None, folder: str | Path | None = None,
               kind: str = "folder", progress=None) -> tuple[dict, EventsProvider]:
    """Open a list of event files as one plate. See `open_folder`."""
    paths = [Path(p) for p in paths]
    errors: list[str] = []
    done = [0]

    def read(p: Path):
        try:
            return _fcs.read_events(p)
        except ValueError as exc:
            msg = str(exc)
            return ValueError(msg if msg.startswith(p.name) else f"{p.name}: {msg}")
        except OSError as exc:
            return ValueError(f"{p.name} could not be opened: {exc.strerror or exc}")

    results = []
    with ThreadPoolExecutor(_workers(len(paths))) as ex:
        for r in ex.map(read, paths):
            results.append(r)
            done[0] += 1
            if progress:
                progress("files read", done[0], len(paths))
    files: list[_fcs.EventFile] = []
    unreadable: list[str] = []
    for p, r in zip(paths, results):
        if isinstance(r, Exception):
            errors.append(str(r))
            unreadable.append(p.name)
        else:
            files.append(r)
    # every file is known by a name that is unique within the plate: the file name, or its path relative to the
    # common folder when two files share a name
    import os

    names = [Path(ev.path).name for ev in files]
    if len(set(names)) != len(names) and files:
        common = os.path.commonpath([str(Path(ev.path).resolve().parent) for ev in files])
        for ev in files:
            if names.count(Path(ev.path).name) > 1:
                ev.name = os.path.relpath(str(Path(ev.path).resolve()), common).replace(os.sep, "/")
    records = []
    std_tokens = _fcs.standard_tokens_in([Path(ev.name).stem for ev in files])
    for i, ev in enumerate(files):
        stem = Path(ev.name).stem
        kw_well, kw_how = _fcs.well_from_keywords(ev.keywords)
        fn_well, fn_how = _fcs.well_from_filename(stem, std_tokens)
        label = _fcs.label_from_keywords(ev.keywords, stem)
        t0 = _fcs.acquisition_time(ev.keywords)
        notes = list(ev.notes)
        well = kw_well or fn_well
        if kw_well and fn_well and kw_well != fn_well:
            notes.append(f"The keywords name well {kw_well} but the file name suggests {fn_well}; the keyword is used.")
        set_aside = None
        if _NOT_WELL.search(label) or _NOT_WELL.search(stem):
            set_aside = "the name suggests setup beads, a wash or a compensation sample rather than a well of the plate"
            well = None
        elif not well:
            set_aside = "no well could be identified (" + (fn_how or "no well keyword") + ")"
        records.append({"file": ev.name, "sha256": ev.sha256, "n_events": ev.n_events, "well": well,
                        "well_keyword": kw_well, "well_from_name": fn_well,
                        "well_origin": kw_how or (fn_how if fn_well else ""), "label": label,
                        "start_time": t0.isoformat() if t0 else None, "datasets": ev.datasets, "version": ev.version,
                        "set_aside": set_aside, "notes": notes, "position": i})
    # labels shared by many files name a group of acquisitions, not a well: take the last part of the file name instead
    counts: dict[str, int] = {}
    for r in records:
        counts[r["label"]] = counts.get(r["label"], 0) + 1
    for r in records:
        if counts[r["label"]] > 3:
            stem = Path(r["file"]).stem
            r["label"] = stem.split("_")[-1].strip() or stem
    # no well positions recorded: place the files in the order of acquisition and say so
    n = len(records)
    n_kw = sum(1 for r in records if r["well_keyword"])
    named = [r["well"] for r in records if r["well"]]
    clashes = len(named) - len(set(named))
    if n and n_kw == 0 and (clashes + sum(1 for r in records if not r["well"] and not _NOT_WELL.search(r["label"]))) > 0.2 * n:
        cand = [r for r in records if not (_NOT_WELL.search(r["label"]) or _NOT_WELL.search(Path(r["file"]).stem))]
        cand.sort(key=lambda r: (r["start_time"] or "", r["position"]))
        order_wells = [f"{row}{col}" for col in range(1, 13) for row in "ABCDEFGH"]
        for k, r in enumerate(cand):
            r["well"] = order_wells[k] if k < 96 else None
            r["well_origin"] = "position in the order of acquisition (the files record no well positions)"
            r["set_aside"] = None if k < 96 else "more than 96 files"
            r["notes"].append("No well position was recorded; the file was placed by its order of acquisition.")
    # repeated acquisitions of a well: the latest is used, the others are set aside
    by_well: dict[str, list[dict]] = {}
    for r in records:
        if r["well"]:
            by_well.setdefault(r["well"], []).append(r)
    for w, rs in by_well.items():
        if len(rs) > 1:
            rs.sort(key=lambda r: (r["start_time"] or "", r["position"]))
            for r in rs[:-1]:
                r["set_aside"] = f"another acquisition of well {w} ({rs[-1]['file']}) was recorded later and is used"
                r["well"] = None
    # order of acquisition
    assigned = [r for r in records if r["well"]]
    if assigned and all(r["start_time"] for r in assigned):
        assigned.sort(key=lambda r: (r["start_time"], r["position"]))
        how = "start time of the acquisition ($DATE and $BTIM)"
    else:
        assigned.sort(key=lambda r: r["position"])
        how = "order of the files (no acquisition times recorded)"
    for k, r in enumerate(assigned, start=1):
        r["order"] = k
    det = _channels.detect(files)
    roles = [det["choice"].get(r) for r in ("fsc", "ssc", "classification", "reporter", "time")]
    for r, ev in zip(records, files):
        r["settings"] = _settings(ev)
    all_names = []
    for ev in files:
        for n in ev.channel_names():
            if n not in all_names:
                all_names.append(n)
    src = {"kind": kind, "path": str(folder or (paths[0].parent if paths else "")), "files": records,
           "channel_names": all_names, "order_basis": how, "errors": errors, "unreadable": unreadable,
           "heights_only": bool(det.get("heights_only"))}
    state = _session.new_state(name or (Path(folder).name if folder else "Plate"), src)
    state["session"]["channel_detection"] = det
    chosen = dict(det["choice"])
    chosen["classification_height"] = det.get("heights", {}).get("classification")
    chosen["fsc_height"] = det.get("heights", {}).get("fsc")
    state = _session.apply(state, {"type": "set_channels", **chosen}, by="importer", source="importer",
                           reason="Proposed from the channel names and the data.")
    labels = {r["well"]: r["label"] for r in records if r["well"]}
    state["session"]["suggestions"] = _plate.suggest(labels)
    provider = EventsProvider({ev.name: ev.path for ev in files}, {ev.name: ev for ev in files})
    provider.ensure(state["session"]["channels"])
    # plate map and panel found in the folder
    if folder:
        fdir = Path(folder)
        panel_file = next((p for p in sorted(fdir.iterdir()) if p.suffix.lower() in (".yaml", ".yml") and _PANEL_NAMES.search(p.stem)), None)
        if panel_file:
            try:
                state = _session.apply(state, {"type": "set_panel", "panel": _panels.read_panel(panel_file)}, by="importer",
                                       source="panel file", reason=f"Read from {panel_file.name}.")
            except (_panels.PanelError, _session.EditError, OSError) as exc:
                state = _source_error(state, f"The panel file {panel_file.name} could not be used: {exc}")
        layout = next((p for p in sorted(fdir.iterdir()) if p.suffix.lower() in (".csv", ".xlsx") and _LAYOUT_NAMES.search(p.stem)), None)
        if layout:
            state = apply_layout(state, layout, by="importer", source="layout file")
    if _panels.usable(state["session"]["panel"]):
        from .analysis import Engine

        eng = Engine(provider)
        if progress:
            progress("gates placed", 0, 1)
        try:
            state = eng.apply(state, [{"type": "auto_gate"}], by="importer", source="importer",
                              reason="Automatic gates derived when the files were opened.")
            if progress:
                progress("gates placed", 1, 1)
        except _session.EditError as exc:
            state["session"]["source"]["errors"].append(str(exc))
    return state, provider


def layout_edit(path: str | Path, levels: int = 8, mapping: dict | None = None) -> dict:
    """The edit that applies a layout file: its wells together with what the file said about itself (columns, columns not
    used, dilutions to confirm, notes), so that every way of reading a layout gives the same items. Raises ValueError."""
    path = Path(path)
    wells = _plate.read_layout(path, levels, mapping)
    return {"type": "set_wells", "wells": dict(wells),
            "layout": {"file": path.name, "columns": wells.columns, "unused": wells.unused, "questions": wells.questions,
                       "notes": wells.notes}}


def apply_layout(state: dict, path: str | Path, by: str = "importer", source: str = "layout file") -> dict:
    """Apply a layout file to a state as the folder import does; a layout that cannot be used is recorded as an error of
    the source (an item of the Plate step) and leaves the plate map as it was."""
    path = Path(path)
    try:
        levels = (state["session"]["panel"]["standards"]["levels"] or 16) if state["session"]["panel"] else 8
        return _session.apply(state, layout_edit(path, levels), by=by, source=source, reason=f"Read from {path.name}.")
    except (ValueError, _session.EditError, OSError) as exc:
        return _source_error(state, f"The plate map {path.name} could not be used: {exc}")


def _source_error(state: dict, message: str) -> dict:
    """A copy of the state with one more error of the source; each error becomes an item of the Plate step."""
    source = state["session"]["source"]
    return dict(state, session=dict(state["session"], source=dict(source, errors=[*source.get("errors", []), message])))


def open_session(state: dict, folder: str | Path, expected: dict[str, str] | None = None) -> tuple[EventsProvider, list[dict]]:
    """The events of a saved session, from the chosen folder, with every difference to the session reported by file
    name before anything is analysed.

    Every file of the session is looked up by its relative path inside `folder` only; a path that would lead outside the
    folder is not followed. Each file is read once into memory, and its checksum is computed from the very bytes that are
    analysed. `expected` maps file names to SHA-256 checksums (default: those recorded in the session). Returns
    (provider, differences): a difference is {"file", "problem": "outside" | "missing" | "unreadable" | "changed",
    "message"}, plus "expected" and "found" for a changed file. Files with a difference are not part of the provider.
    """
    root = Path(folder).resolve()
    records = [f for f in state["session"]["source"].get("files", []) if f.get("file")]
    expected = dict(expected) if expected is not None else {f["file"]: f.get("sha256") for f in records}
    paths, differences = {}, []
    for name in expected:
        p = (root / name).resolve()
        if not p.is_relative_to(root):
            differences.append({"file": name, "problem": "outside", "message": f"{name} would lie outside the chosen folder and was not read."})
        elif not p.is_file():
            differences.append({"file": name, "problem": "missing", "message": f"{name} is not in the chosen folder."})
        else:
            paths[name] = str(p)
    provider = EventsProvider(paths)
    errors = provider.read_all()
    for name, msg in errors.items():
        differences.append({"file": name, "problem": "unreadable", "message": msg})
    for name in list(paths):
        if name in errors:
            continue
        want, got = expected.get(name), provider.sha256(name)
        if want and got != want:
            differences.append({"file": name, "problem": "changed", "expected": want, "found": got,
                                "message": f"{name} is not the file that was analysed: its checksum differs from the one in the session."})
    bad = {d["file"] for d in differences}
    if bad:
        provider = EventsProvider({n: p for n, p in paths.items() if n not in bad},
                                  preloaded={n: ev for n, ev in provider._files.items() if n not in bad})
    return provider, differences


def open_folder(path: str | Path, name: str | None = None, progress=None) -> tuple[dict, EventsProvider]:
    """Open every event file of a folder as one plate. Returns (state, events provider).

    `progress(phase, done, total)` is called as files are read and gates placed, if given.
    """
    folder = Path(path)
    if not folder.is_dir():
        raise ValueError(f"{folder} is not a folder.")
    files = list_event_files(folder)
    if not files:
        raise ValueError(f"The folder {folder.name} contains no FCS or event CSV files.")
    return open_files(files, name=name or folder.name, folder=folder, progress=progress)
