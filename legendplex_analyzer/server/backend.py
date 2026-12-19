"""The single place where the server calls the analysis engine and the figure renderer.

The server never reaches into the engine elsewhere, so that a change of an engine signature is absorbed here.
Optional keyword arguments (for example a progress callback) are passed only to functions that accept them.
"""
from __future__ import annotations

import hashlib
import importlib
import inspect
import os
from pathlib import Path
from typing import Any, Callable

ProgressFn = Callable[..., None]


def _mod(name: str):
    return importlib.import_module(f"legendplex_analyzer.{name}")


def call(fn: Callable, *args, **kwargs):
    """Call ``fn`` with the positional arguments and those keyword arguments that it accepts."""
    try:
        sig = inspect.signature(fn)
    except (TypeError, ValueError):
        return fn(*args, **kwargs)
    params = sig.parameters.values()
    if any(p.kind is p.VAR_KEYWORD for p in params):
        return fn(*args, **kwargs)
    names = {p.name for p in params if p.kind in (p.KEYWORD_ONLY, p.POSITIONAL_OR_KEYWORD)}
    return fn(*args, **{k: v for k, v in kwargs.items() if k in names and v is not None})


def sha256_file(path: str | os.PathLike, chunk: int = 1 << 20) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            b = f.read(chunk)
            if not b:
                break
            h.update(b)
    return h.hexdigest()


class ChangedFiles(Exception):
    """Raw files of a saved session that are missing or differ from those that were analysed, by file name."""

    def __init__(self, detail: str, missing: list, different: list):
        super().__init__(detail)
        self.detail, self.missing, self.different = detail, list(missing), list(different)


class Backend:
    """Calls into ``legendplex_analyzer.engine`` and ``legendplex_analyzer.export.figures``."""

    # ---------------------------------------------------------------- modules
    @property
    def session(self):
        return _mod("engine.session")

    @property
    def analysis(self):
        return _mod("engine.analysis")

    @property
    def importer(self):
        return _mod("engine.importer")

    # ---------------------------------------------------------------- opening
    def open_folder(self, path: str | os.PathLike, name: str | None = None, progress: ProgressFn | None = None):
        """(state, provider) for a folder of raw files."""
        return call(self.importer.open_folder, str(path), name=name, progress=progress)

    def write_demo(self, folder: str | os.PathLike, progress: ProgressFn | None = None, seed: int | None = None):
        """Write the simulated demonstration plate (raw files, plate map and panel) into ``folder``."""
        sim = _mod("engine.simulate")
        for name in ("write_demo", "demo_plate", "write_demo_plate"):
            fn = getattr(sim, name, None)
            if callable(fn):
                return call(fn, str(folder), progress=progress, seed=seed)
        fn = getattr(sim, "make_plate", None)
        if callable(fn):
            return call(fn, folder=str(folder), seed=seed, progress=progress)
        raise RuntimeError("The simulator offers no function that writes the demonstration plate.")

    def provider_for(self, folder: str | os.PathLike, state: dict, progress: ProgressFn | None = None):
        """A provider of events for a saved state whose raw files lie in ``folder``.

        The engine's ``importer.open_session`` looks every recorded file up by its relative path inside ``folder``,
        reads it once, and computes its checksum from the very bytes it analyses. Missing, unreadable or changed
        files raise ``ChangedFiles`` with their names and the engine's messages; nothing is analysed then.
        """
        imp = self.importer
        files = [f for f in files_of(state) if f.get("file")]
        expected = {f["file"]: f.get("sha256") for f in files}
        fn = getattr(imp, "open_session", None)
        if callable(fn):
            provider, differences = fn(state, str(folder), expected=expected)
            if differences:
                missing = [d["file"] for d in differences if d.get("problem") != "changed"]
                different = [d["file"] for d in differences if d.get("problem") == "changed"]
                raise ChangedFiles("; ".join(d.get("message", "") for d in differences), missing, different)
        else:
            provider = imp.EventsProvider({f: str(Path(folder) / f) for f in expected})
        session = state.get("session") or {}
        if callable(getattr(provider, "ensure", None)):
            provider.ensure(session.get("channels") or {})
        self._check(provider, expected)
        return provider

    def check_recorded(self, provider, state: dict) -> None:
        """For a newly opened folder: the checksums recorded in the state must be those of the bytes analysed."""
        if callable(getattr(provider, "sha256", None)):
            self._check(provider, {f["file"]: f.get("sha256") for f in files_of(state) if f.get("file")})

    @staticmethod
    def _check(provider, expected: dict) -> None:
        """Compare the checksums of the bytes the provider analyses with the recorded ones."""
        fn = getattr(provider, "sha256", None)
        got = {}
        for name in expected:
            try:
                got[name] = fn(name) if callable(fn) else (getattr(provider, "_sha", {}) or {}).get(name)
            except (KeyError, OSError):
                got[name] = None
        different = [n for n, want in expected.items() if want and got.get(n) and got[n] != want]
        missing = [n for n, want in expected.items() if want and not got.get(n)]
        if different or missing:
            raise ChangedFiles("The raw files differ from those that were analysed.", missing, different)

    def engine(self, provider):
        return self.analysis.Engine(provider)

    # ---------------------------------------------------------------- state
    def apply_edits(self, engine, state: dict, edits: list[dict], *, by: str = "", reason: str = "",
                    source: str = "operator") -> dict:
        """The state after a batch of edits, applied together (the engine completes data-dependent edits)."""
        fn = getattr(engine, "apply", None)
        if callable(fn):
            return call(fn, state, edits, by=by, reason=reason, source=source)
        for e in edits:
            state = call(self.session.apply, state, e, by=by, reason=reason, source=source)
        return state

    def load(self, path: str | os.PathLike):
        """A saved session as the engine reads it: every state of its history validated (raises ValueError)."""
        return self.session.load(str(path))

    def new_history(self, state: dict):
        return self.session.History(state)

    def history_document(self, history) -> dict:
        """The saved form of a history, as the engine's ``session.save`` writes it."""
        return {"format": getattr(self.session, "FORMAT", "legendplex-analyzer-session/1"), "state": history.state,
                "undo": list(getattr(history, "_undo", []))[-50:], "redo": list(getattr(history, "_redo", []))[-50:],
                "journal": list(getattr(history, "journal", []))}



    def compute(self, engine, state: dict, progress: ProgressFn | None = None, intervals: str | None = None) -> dict:
        """The analysis of a state. ``intervals="full"`` asks for completed confidence intervals; by default the
        engine may return point estimates first (``intervals_pending``) after a change of many curves."""
        return call(engine.compute, state, progress=progress, intervals=intervals)

    def preview(self, engine, state: dict, edits: list[dict]):
        fn = getattr(engine, "preview", None)
        if callable(fn):
            return fn(state, edits)
        return None

    def events(self, engine, state: dict, wells: list[str] | None, max_events: int | None):
        """Events of wells (all wells when ``wells`` is None)."""
        return call(engine.events, state, "*" if wells is None else wells, max_n=max_events, max=max_events,
                    max_events=max_events)

    def gate_counts(self, engine, state: dict, tightness: float) -> dict:
        """Plate ovals at another tightness and the gated beads per well and size class; nothing is applied."""
        return engine.gate_counts(state, float(tightness))

    def effects(self, engine, before: dict, after: dict, edits: list[dict]):
        fn = getattr(engine, "effects", None)
        return fn(before, after, edits) if callable(fn) else None

    def stages(self, engine, state: dict):
        fn = getattr(engine, "stages", None)
        return fn(state) if callable(fn) else None

    def ridges(self, engine, state: dict, bead: str):
        return call(engine.ridges, state, bead)

    def read_number(self, text, what: str = "The number") -> float:
        """A typed or pasted number, read by the engine's one reader ("1,000" is one thousand). Raises ValueError."""
        return _mod("engine.numbers").read_number(text, what)

    # ---------------------------------------------------------------- library
    def panels_library(self) -> list:
        return list(_mod("engine.panels").load_library())

    def read_certificate(self, text: str, panel: dict) -> dict:
        """Lines of analyte and top concentration copied from a kit certificate, matched to the beads of ``panel``
        and converted to its unit by the engine."""
        return _mod("engine.panels").read_certificate(text, panel)

    def plate_presets(self) -> Any:
        return _mod("engine.plate").presets()

    def read_layout(self, path: str | os.PathLike, levels: int | None = None, mapping: dict | None = None) -> dict:
        """The wells of a layout file with how each column was understood (``columns``) and ``notes``."""
        plate = _mod("engine.plate")
        layout = call(plate.read_layout, str(path), levels=levels, mapping=mapping)
        fields = list(getattr(plate, "COLUMN_SYNONYMS", {}) or [])
        return {"wells": dict(layout), "columns": dict(getattr(layout, "columns", {}) or {}),
                "plan": list(getattr(layout, "plan", []) or []),
                "notes": list(getattr(layout, "notes", []) or []), "fields": fields}

    def write_layout(self, state: dict, path: str | os.PathLike):
        return call(_mod("engine.plate").write_layout, state, str(path))

    def read_panel(self, path: str | os.PathLike):
        return _mod("engine.panels").read_panel(str(path))

    def write_panel(self, panel: dict, path: str | os.PathLike):
        return _mod("engine.panels").write_panel(panel, str(path))

    # ---------------------------------------------------------------- figures
    def figure(self, kind: str, fmt: str, state: dict, analysis: dict, engine, **args) -> bytes:
        figures = _mod("export.figures")
        engine = WellEvents(engine, state) if engine is not None else None
        fn = getattr(figures, "render", None)
        if callable(fn):
            return call(fn, kind, state, analysis, engine, fmt=fmt, **args)
        fn = getattr(figures, kind, None)
        if callable(fn):
            return call(fn, state, analysis, engine, fmt=fmt, **args)
        raise LookupError(f"There is no figure of the kind “{kind}”.")


class WellEvents:
    """The events of single wells for the figures: ``events(well)`` gives the arrays of one well with the size
    class and bead identity of every event."""

    def __init__(self, engine, state: dict):
        self.engine, self.state = engine, state

    def events(self, well: str) -> dict:
        fn = getattr(self.engine, "labels", None)
        if callable(fn):
            d = fn(self.state, well)
            if d:
                return d
        result = self.engine.events(self.state, [well], 50000)
        if isinstance(result, tuple) and len(result) == 2 and isinstance(result[0], dict):
            header, planes = result
            fields = header.get("fields") or []
            if header.get("wells"):
                return {f: planes[k] for k, f in enumerate(fields)}
        raise KeyError(well)


def files_of(state: dict) -> list[dict]:
    """The raw files recorded in a state: file name, well, SHA-256 checksum and number of events."""
    if not isinstance(state, dict):
        return []
    session = state.get("session") if isinstance(state.get("session"), dict) else state
    files = ((session.get("source") or {}).get("files") if isinstance(session.get("source"), dict) else None)
    if files is None:
        files = session.get("files")
    out: list[dict] = []
    if isinstance(files, dict):
        for k, v in files.items():
            out.append({"well": k, **(v if isinstance(v, dict) else {"file": v})})
    elif isinstance(files, list):
        out = [dict(f) for f in files if isinstance(f, dict)]
    return out


def fcs_count(folder: str | os.PathLike, limit: int = 100000, deadline: float | None = None) -> int | None:
    """Number of flow cytometry files directly inside ``folder`` (FCS and LMD files).

    With ``deadline`` (a value of ``time.monotonic()``), counting stops when the deadline passes and None is
    returned: on slow or synchronised drives a folder listing can take seconds.
    """
    import time
    n = 0
    try:
        with os.scandir(folder) as it:
            for k, e in enumerate(it):
                if deadline is not None and k % 64 == 0 and time.monotonic() > deadline:
                    return None
                name = e.name
                if name.lower().endswith((".fcs", ".lmd")) and not name.startswith("."):
                    try:
                        if e.is_file():
                            n += 1
                    except OSError:
                        continue
                if n >= limit:
                    break
    except OSError:
        return 0
    return n
