"""The local web server of LegendPlex Analyzer.

``main()`` starts the server on 127.0.0.1 (port 8765, or a free port if that one is taken), prints the address
with its access key, and opens the browser. ``create_app()`` builds the application for tests and for other
programs. All routes of the browser interface lie below ``/api`` and are described in the design specification
(section 4); the protection of the server is described in ``security.py``.

Access (contract with the browser; details in ``security.py``)
    The terminal prints ``http://127.0.0.1:PORT/#code=CODE``. The page reads ``code`` from the fragment, removes
    it from the address (``history.replaceState``) and sends ``POST /api/access`` with ``{"code": CODE}``; the
    answer is ``{"token": TOKEN}`` (status 403 for a used or unknown code; each code works once). The page keeps
    the token in memory and in ``sessionStorage`` and sends ``X-LPA-Token: TOKEN`` with every request below
    ``/api``, including images, downloads and streams (fetched with the header, then shown from a blob). Without
    a token every ``/api`` request is answered with 401; the page then asks the user to press Enter in the
    terminal where the application runs, which prints a new address with a new code. No cookie is used. ``Host``
    must be ``127.0.0.1:PORT``, ``localhost:PORT`` or ``[::1]:PORT``; an ``Origin`` header, when present, must be
    ``http://`` with the same host and port.

Sessions
    A session is one plate under analysis. It lives in memory while the application runs and is saved after every
    change to ``<sessions folder>/<id>/session.json`` (default sessions folder: ``~/LegendPlexAnalyzer/sessions``;
    set ``--sessions``, the environment variable ``LEGENDPLEX_ANALYZER_SESSIONS``, or the key ``sessions_dir`` of
    ``config.yaml`` in the settings folder named by ``config_dir`` to change it). Raw files are never modified.
    Uploaded raw files and the files of the demonstration plate are kept in the session's own folder. A session
    file written in another format than the engine's current one is refused with a message.

Long work and progress
    Opening a folder and the first analysis run in a worker thread. ``POST /api/sessions`` answers at once with
    status 202 and ``{"id", "name", "status": "loading", "progress"}``. The browser then asks
    ``GET /api/sessions/{id}/progress`` about twice per second and receives
    ``{"status": "loading"|"ready"|"error", "phase", "done", "total", "fraction", "message", "error"}``.
    When the status is ``ready``, ``GET /state`` and ``GET /analysis`` answer; before that they answer 409 with
    the progress. Scripts may add ``?wait=true`` to ``POST /api/sessions`` to receive the finished state.

Sources of a session (``POST /api/sessions``)
    ``{"source": "folder", "path", "name"?}`` a folder of raw files; ``{"source": "demo"}`` the simulated
    demonstration plate; ``{"source": "saved", "id", "path"?}`` a session from the recent list; ``{"source":
    "session_file", "path", "folder"?}`` a session file saved elsewhere. When the raw files of a saved session are
    no longer where they were, the answer is 409 with ``"need": "folder"``; the browser asks for the folder that
    now holds them and repeats the request with ``path``. The files found there must have the recorded SHA-256
    checksums.

Edits
    ``POST /edits``, ``/preview``, ``/undo`` and ``/redo`` accept ``base_rev``: the revision the browser last saw.
    If the session has changed since, the request is refused with 409 and ``{"detail", "state"}``. An optional
    ``request_id`` makes a repeated request harmless: the first answer is returned again. The edits of one request
    are applied together or not at all, they form one revision, one entry of the decision log and one step of undo,
    and the edits of one session are applied one request at a time.

Confidence intervals
    The first analysis of a session is always complete: opening (a folder, the demonstration plate or a saved
    session) ends only when the confidence intervals are computed. After an edit that refits more than two curves
    at once, the engine returns point estimates first: the answer of ``POST /edits`` (and of undo and redo) then
    carries ``analysis.intervals_pending: true`` and ``state.intervals_pending: true``. The server completes the
    intervals in the background and replaces the analysis under the same revision. The browser learns of it by one
    request, ``GET /api/sessions/{id}/analysis?complete=true``, which answers as soon as the intervals of the newest
    revision are complete (a few seconds) and never waits for a revision that a newer edit has replaced: it then
    answers for the newest one, whose ``rev`` the browser compares with its own. ``GET /state`` reports
    ``intervals_pending`` as well. Exports, figures and the Assistant (``handle.analysis()``) always use completed
    intervals; ``handle.current_analysis()`` gives the analysis as it stands.

Effects of an edit
    ``POST /edits`` and ``POST /preview`` return ``effects``: results in wells other than the edited ones whose
    status changed or whose value moved by more than 2% (the engine's list; null if the engine offers none). An
    edit that carries out the proposed action of an open review item also resolves that item, in the same step,
    with the action's label as the resolution and the request's reason as the note.

Additional routes (beside those of the specification)
    ``POST /api/numbers`` (typed numbers read by the engine's one reader); ``POST /api/panels/certificate``
    (top concentrations copied from a kit certificate, matched to the panel by the engine); ``GET /api/sessions/{id}/progress``;
    ``GET /api/sessions/{id}/gate_counts?tightness=0.15`` (plate ovals and
    gated beads per well and size class at another tightness, without changing anything; when a newer request
    arrives before an older one has started computing, the older one is answered with 409 and
    ``"superseded": true``); ``GET /api/plate/presets``; ``POST /api/plate/layout`` (a layout file,
    answered with the wells it describes); ``POST /api/panels/import`` (a panel file, answered with the panel);
    exports ``results_wide.csv`` (adjusted for dilution), ``results_wide_in_well.csv``, ``layout.csv`` and
    ``panel.yaml``; figures also as PDF.
"""
from __future__ import annotations

import argparse
import collections
import contextlib
import csv
import datetime as _dt
import hashlib
import io
import json
import math
import os
import platform
import re
import secrets
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import traceback
import zipfile
from pathlib import Path
from typing import Any

from fastapi import APIRouter, FastAPI, Request
from fastapi.responses import FileResponse, HTMLResponse, Response
from fastapi.staticfiles import StaticFiles

from ..assistant.usage import assistant_summary
from . import events as frames
from .backend import Backend, ChangedFiles, fcs_count, files_of, sha256_file
from .security import (DOCUMENT_CSP, SecurityConfig, SecurityMiddleware, is_within, safe_filename,
                       safe_join, unique_name)

APP_NAME = "LegendPlex Analyzer"
DEFAULT_PORT = 8765
SESSION_FORMAT = "legendplex-analyzer-session"   # the engine appends the number of the format, for example "/2"
WEB_DIR = Path(__file__).resolve().parent.parent / "web"
ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
SOURCES = {"operator", "assistant", "batch", "automatic"}
MAX_EDITS = 5000
MAX_NUMBERS = 200                 # texts read by one request to /api/numbers
MAX_CERTIFICATE = 100 * 1024      # bytes of text copied from a kit certificate
KEEP_ANALYSES = 8                 # undo steps whose analysis is kept in memory (older ones are recomputed)
FIGURE_LOCK = threading.Lock()    # the plotting library is not safe to use from several threads at once


def now_iso() -> str:
    return _dt.datetime.now().astimezone().isoformat(timespec="seconds")


def version() -> str:
    try:
        from .. import __version__  # type: ignore[attr-defined]
        return str(__version__)
    except Exception:
        return ""


# --------------------------------------------------------------------------------------------------------------
# JSON
# --------------------------------------------------------------------------------------------------------------
def to_jsonable(obj: Any) -> Any:
    """Plain JSON data: numpy types become Python numbers, NaN and infinity become null, paths become text."""
    if obj is None or isinstance(obj, (str, bool)):
        return obj
    if isinstance(obj, int):
        return obj
    if isinstance(obj, float):
        return obj if math.isfinite(obj) else None
    if isinstance(obj, dict):
        return {str(k): to_jsonable(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple, set, frozenset)):
        return [to_jsonable(v) for v in obj]
    if isinstance(obj, Path):
        return str(obj)
    mod = type(obj).__module__
    if mod.startswith("numpy"):
        if hasattr(obj, "tolist"):
            return to_jsonable(obj.tolist())
        return to_jsonable(obj.item())
    if mod.startswith("pandas"):
        if hasattr(obj, "to_dict"):
            try:
                return to_jsonable(obj.to_dict(orient="split"))
            except TypeError:
                return to_jsonable(obj.to_dict())
        return None if str(obj) in ("NaT", "<NA>", "nan") else str(obj)
    if hasattr(obj, "__dataclass_fields__"):
        import dataclasses
        return to_jsonable(dataclasses.asdict(obj))
    if isinstance(obj, (_dt.datetime, _dt.date)):
        return obj.isoformat()
    if isinstance(obj, bytes):
        return obj.decode("utf-8", "replace")
    return str(obj)


def dumps(obj: Any) -> bytes:
    """JSON text of ``obj``. Plain data is written directly; anything else is converted by ``to_jsonable`` first."""
    try:
        return json.dumps(obj, allow_nan=False, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    except (TypeError, ValueError):
        return json.dumps(to_jsonable(obj), allow_nan=False, separators=(",", ":"),
                          ensure_ascii=False).encode("utf-8")


class JSON(Response):
    """JSON response that accepts numpy values and writes undefined numbers as null."""

    media_type = "application/json"

    def render(self, content: Any) -> bytes:
        return dumps(content)


def problem(status: int, detail: str, **extra) -> JSON:
    return JSON({"detail": detail, **extra}, status_code=status)


# --------------------------------------------------------------------------------------------------------------
# Folders and settings
# --------------------------------------------------------------------------------------------------------------
def config_dir() -> Path:
    """The folder of the user's settings, shared by every part of the application.

    ``LEGENDPLEX_ANALYZER_CONFIG`` names it explicitly; otherwise it is ``%APPDATA%\\legendplex-analyzer`` on
    Windows and ``~/.config/legendplex-analyzer`` (or under ``XDG_CONFIG_HOME``) elsewhere. ``serve`` exports the
    folder it uses as ``LEGENDPLEX_ANALYZER_CONFIG``, so that the Assistant, which reads that variable, keeps its
    settings in the same folder.
    """
    env = os.environ.get("LEGENDPLEX_ANALYZER_CONFIG")
    if env:
        return Path(env).expanduser()
    if os.name == "nt":
        base = Path(os.environ.get("APPDATA") or Path.home() / "AppData" / "Roaming")
    else:
        base = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    return base / "legendplex-analyzer"


def user_settings() -> dict:
    """The user's settings file, ``config.yaml`` in the settings folder (the key ``sessions_dir`` is read here)."""
    p = config_dir() / "config.yaml"
    try:
        import yaml
        data = yaml.safe_load(p.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError, ImportError):
        return {}
    except Exception:                                            # a malformed file must not stop the application
        return {}


def default_sessions_dir() -> Path:
    env = os.environ.get("LEGENDPLEX_ANALYZER_SESSIONS")
    if env:
        return Path(env).expanduser()
    s = user_settings().get("sessions_dir")
    if s:
        return Path(s).expanduser()
    return Path.home() / "LegendPlexAnalyzer" / "sessions"


def atomic_write(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".tmp-", dir=str(path.parent))
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        os.replace(tmp, path)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise


# --------------------------------------------------------------------------------------------------------------
# Progress of long work
# --------------------------------------------------------------------------------------------------------------
class Progress:
    """Progress of the work of a session, as the browser reads it."""

    def __init__(self):
        self.status = "loading"
        self.phase = "Starting"
        self.done = 0
        self.total = 0
        self.message = ""
        self.error = None
        self.started = time.time()
        self.extra: dict = {}

    def set_phase(self, phase: str, total: int = 0, step: int | None = None, steps: int | None = None):
        """Start a phase of the work; ``step`` of ``steps`` gives a coarse fraction when the work reports none."""
        self.phase, self.done, self.total = phase, 0, total
        if step is not None and steps:
            self.extra.update({"step": step, "steps": steps})

    def callback(self, *args, **kwargs):
        """Progress callback handed to the engine; accepts (done, total, text), (fraction, text) or keywords."""
        nums = [a for a in args if isinstance(a, (int, float)) and not isinstance(a, bool)]
        texts = [a for a in args if isinstance(a, str)]
        if "done" in kwargs:
            self.done = int(kwargs["done"])
        if "total" in kwargs:
            self.total = int(kwargs["total"])
        if "fraction" in kwargs:
            self.done, self.total = round(float(kwargs["fraction"]) * 1000), 1000
        if len(nums) >= 2:
            self.done, self.total = int(nums[0]), int(nums[1])
        elif len(nums) == 1:
            f = float(nums[0])
            self.done, self.total = (round(f * 1000), 1000) if f <= 1 else (int(f), max(self.total, int(f)))
        msg = kwargs.get("message") or kwargs.get("phase") or (texts[0] if texts else None)
        if msg:
            self.message = str(msg)

    def as_dict(self) -> dict:
        frac = (self.done / self.total) if self.total and self.done else None
        steps = self.extra.get("steps")
        if steps:
            within = frac or 0.0
            frac = (self.extra.get("step", 1) - 1 + within) / steps
        if self.status == "ready":
            frac = 1.0
        if frac is not None:                                     # the bar never moves backwards
            frac = self._shown = max(frac, getattr(self, "_shown", 0.0))
        return {"status": self.status, "phase": self.phase, "done": self.done, "total": self.total,
                "fraction": None if frac is None else max(0.0, min(1.0, frac)), "message": self.message,
                "error": self.error, "seconds": round(time.time() - self.started, 1), **self.extra}


class StaleRevision(Exception):
    pass


class NotReady(Exception):
    pass


class EditRejected(Exception):
    pass


# --------------------------------------------------------------------------------------------------------------
# One session
# --------------------------------------------------------------------------------------------------------------
class Session:
    """One plate under analysis. Implements the ``SessionHandle`` interface of the specification (section 8).

    The state of the engine is ``{"rev", "session", "log"}``: the revision, the description of the analysis and
    the decision log. Undo and redo use the engine's ``History``; every state is treated as immutable, so the
    analysis of a state seen before is taken from a small cache instead of being computed again.
    """

    def __init__(self, store: "SessionStore", sid: str, name: str, source: str, folder: str | None):
        self.store = store
        self.backend: Backend = store.backend
        self.id = sid
        self._name = name
        self.source = source
        self.folder = folder
        self.dir = store.root / sid
        self.lock = threading.RLock()
        self.progress = Progress()
        self.history = None                         # the engine's History: current state, undo and redo
        self.provider = None
        self.engine = None
        self._analysis: dict | None = None
        self._cache: collections.OrderedDict[int, tuple[dict, dict]] = collections.OrderedDict()
        self.assistant_log: list[dict] = []
        self._assistant_pending: dict[str, dict] = {}
        self.recent: collections.OrderedDict[str, dict] = collections.OrderedDict()
        self.created = now_iso()
        self.modified = self.created
        self.thread: threading.Thread | None = None
        self._saver = Saver(self)
        self._figures: collections.OrderedDict[tuple, bytes] = collections.OrderedDict()
        self._counts_gen = 0                         # number of the latest request for gate counts
        self._counts_lock = threading.Lock()         # one computation of gate counts at a time

    # ---------------------------------------------------------------- basic properties
    @property
    def _state(self) -> dict | None:
        return self.history.state if self.history is not None else None

    @property
    def rev(self) -> int:
        st = self._state
        return int(st.get("rev", 0)) if st else 0

    @property
    def name(self) -> str:
        st = self._state
        if st and isinstance(st.get("session"), dict) and st["session"].get("name"):
            return str(st["session"]["name"])
        return self._name

    @name.setter
    def name(self, value: str):
        self._name = value

    @property
    def files(self) -> list[dict]:
        return files_of(self._state or {})

    @property
    def status(self) -> str:
        return self.progress.status

    def require_ready(self):
        if self.progress.status != "ready" or self.history is None:
            raise NotReady()

    # ---------------------------------------------------------------- loading
    def start(self, work, *args):
        def run():
            try:
                work(*args)
                self.progress.status = "ready"
                self.progress.phase = "Ready"
                self.progress.message = ""
            except Exception as exc:                            # shown to the operator in the browser
                traceback.print_exc()
                self.progress.status = "error"
                self.progress.error = f"{exc}" or type(exc).__name__
        self.thread = threading.Thread(target=run, name=f"session-{self.id}", daemon=True)
        self.thread.start()

    def _initial(self, history, provider):
        """The first analysis, with complete confidence intervals: opening ends only when they are computed."""
        self.progress.set_phase("Placing gates, fitting curves and computing concentrations",
                                step=self.progress.extra.get("steps", 2), steps=self.progress.extra.get("steps", 2))
        engine = self.backend.engine(provider)
        analysis = self.backend.compute(engine, history.state, progress=self.progress.callback, intervals="full")
        with self.lock:
            self.history, self.provider, self.engine = history, provider, engine
            self._set_analysis(history.state, analysis)
            self.autosave()

    def load_folder(self, folder: str, name: str | None = None):
        steps = self.progress.extra.get("steps") or 2
        self.progress.set_phase("Reading the raw files", fcs_count(folder), step=steps - 1, steps=steps)
        state, provider = self.backend.open_folder(folder, name=name, progress=self.progress.callback)
        self.backend.check_recorded(provider, state)       # the recorded checksums are those of the bytes analysed
        self._initial(self.backend.new_history(state), provider)

    def load_demo(self, name: str | None = None):
        raw = self.dir / "raw"
        raw.mkdir(parents=True, exist_ok=True)
        self.progress.set_phase("Writing the simulated demonstration plate", step=1, steps=3)
        self.backend.write_demo(raw, progress=self.progress.callback)
        self.folder = str(raw)
        self.load_folder(str(raw), name or self._name)

    def load_saved(self, data: dict, folder: str, history=None):
        """Open a saved session (``history`` as validated by the engine). The engine reads every file once and
        compares the checksum of exactly the bytes it analyses with the recorded one; any difference stops the
        opening and is reported by file name."""
        self.progress.set_phase("Reading the raw files", fcs_count(folder), step=1, steps=2)
        history = history if history is not None else self.backend.load(Path(self.dir) / "session.json")
        try:
            provider = self.backend.provider_for(folder, history.state, progress=self.progress.callback)
        except ChangedFiles as exc:
            self.progress.extra.update({"need": "folder", "missing": exc.missing, "different": exc.different,
                                        "report": exc.detail,
                                        "choices": ["choose_folder", "new_session"],
                                        "new_session": {"source": "folder", "path": folder}})
            raise ChangedFiles(changed_detail(exc.missing, exc.different), exc.missing, exc.different) from None
        self.assistant_log = list(data.get("assistant") or [])
        self.created = (data.get("server") or {}).get("created") or self.created
        self._initial(history, provider)

    # ---------------------------------------------------------------- analysis cache
    def _set_analysis(self, state: dict, analysis: dict):
        analysis = dict(analysis)
        analysis["rev"] = int(state.get("rev", 0))
        self._analysis = analysis
        key = id(state.get("session"))
        self._cache[key] = (state.get("session"), analysis)
        self._cache.move_to_end(key)
        while len(self._cache) > KEEP_ANALYSES:
            self._cache.popitem(last=False)

    def _analysis_of(self, state: dict) -> dict:
        hit = self._cache.get(id(state.get("session")))
        if hit is not None and hit[0] is state.get("session"):
            return hit[1]
        return self.backend.compute(self.engine, state)

    # ---------------------------------------------------------------- confidence intervals
    @property
    def intervals_pending(self) -> bool:
        return bool((self._analysis or {}).get("intervals_pending"))

    def _complete_later(self) -> None:
        """Complete the confidence intervals of the current analysis in the background, if they are pending.

        The completed analysis replaces the current one under the same revision (only if the state has not
        changed meanwhile); waiters of ``GET /analysis?complete=true`` are woken.
        """
        with self.lock:
            if not self.intervals_pending or self.history is None:
                return
            state, rev = self._state, self.rev

        def run():
            try:
                full = self.backend.compute(self.engine, state, intervals="full")
            except Exception:                                    # the point estimates stay; exports complete them
                traceback.print_exc()
                return
            with self.lock:
                if self._state is state and self.rev == rev:
                    self._set_analysis(state, full)
                    for key in [k for k in self._figures if k[0] == rev]:
                        del self._figures[key]
                    self.autosave()
        threading.Thread(target=run, name=f"intervals-{self.id}", daemon=True).start()

    def completed_analysis(self) -> dict:
        """The current analysis with completed intervals (computed now if still pending)."""
        with self.lock:
            self.require_ready()
            state, analysis = self._state, self._analysis
        if not (analysis or {}).get("intervals_pending"):
            return analysis  # type: ignore[return-value]
        full = self.backend.compute(self.engine, state, intervals="full")
        with self.lock:
            if self._state is state:
                self._set_analysis(state, full)
                return self._analysis  # type: ignore[return-value]
        full = dict(full)
        full["rev"] = int(state.get("rev", 0))
        return full

    def wait_complete(self, timeout: float = 120.0) -> dict:
        """The analysis of the newest revision with complete intervals.

        The intervals are completed here if the background computation has not done so yet (the engine computes
        them once; whichever request comes second finds them ready). When a newer edit replaces the revision in the
        meantime, the answer is for the newest revision. After ``timeout`` seconds the analysis as it stands is
        returned.
        """
        deadline = time.monotonic() + timeout
        while True:
            self.require_ready()
            with self.lock:
                rev = self.rev
                if not self.intervals_pending:
                    return self._analysis  # type: ignore[return-value]
            full = self.completed_analysis()
            with self.lock:
                if self.rev == rev and full.get("rev") == rev:
                    return full
                if not self.intervals_pending:
                    return self._analysis  # type: ignore[return-value]
            if time.monotonic() > deadline:
                return self._analysis  # type: ignore[return-value]

    # ---------------------------------------------------------------- SessionHandle
    def analysis(self) -> dict:
        """The analysis with completed intervals (the Assistant and the exports use this)."""
        return self.completed_analysis()

    def current_analysis(self) -> dict:
        """The latest analysis as it stands, possibly with intervals still pending (fast; for the browser)."""
        self.require_ready()
        return self._analysis  # type: ignore[return-value]

    def log(self) -> list[dict]:
        """The decision log of the changes in effect, oldest first."""
        st = self._state or {}
        return list(st.get("log") or [])

    def state_view(self) -> dict:
        """The answer of GET /state."""
        st = self._state
        records = self.assistant_records()
        return {"rev": self.rev, "can_undo": bool(self.history and self.history.can_undo),
                "can_redo": bool(self.history and self.history.can_redo), "id": self.id, "name": self.name,
                "source": self.source, "folder": self.folder, "status": self.progress.status,
                "created": self.created, "modified": self.modified,
                "session": (st or {}).get("session"), "log": self.log(),
                "stages": self._stages(), "assistant_used": bool(records),
                "assistant_summary": assistant_summary(records),
                "intervals_pending": self.intervals_pending}

    def _stages(self) -> dict:
        st = self._state or {}
        try:
            got = self.backend.stages(self.engine, st) if self.engine is not None and st else None
        except Exception:
            got = None
        return got if isinstance(got, dict) else stages(st, self._analysis or {})

    def state(self) -> dict:                       # noqa: D401 - name fixed by the specification
        self.require_ready()
        return self.state_view()

    def _check(self, base_rev, request_id):
        if request_id and request_id in self.recent:
            return self.recent[request_id]
        if base_rev is not None and int(base_rev) != self.rev:
            raise StaleRevision()
        return None

    def _remember(self, request_id, answer):
        if request_id:
            self.recent[request_id] = answer
            while len(self.recent) > 100:
                self.recent.popitem(last=False)

    def _apply_all(self, state: dict, edits: list[dict], by: str = "", reason: str = "",
                   source: str = "operator") -> dict:
        try:
            return self.backend.apply_edits(self.engine, state, edits, by=by, reason=reason, source=source)
        except (ValueError, KeyError, TypeError) as exc:
            kinds = ", ".join(dict.fromkeys(str(e.get("type")) for e in edits))
            raise EditRejected(f"The change ({kinds}) was not applied: {exc}") from exc

    def apply(self, edits: list[dict], *, by: str = "", reason: str = "", source: str = "operator",
              base_rev: int | None = None, request_id: str | None = None) -> dict:
        with self.lock:
            self.require_ready()
            cached = self._check(base_rev, request_id)
            if cached is not None:
                return cached
            before = self._state
            batch = list(edits) + resolutions_for(edits, self._analysis or {}, reason)
            src = source if source in SOURCES else "operator"
            after = self._apply_all(before, batch, by=by or "operator", reason=reason, source=src)
            after = collapse_batch(before, after, by=by or "operator", reason=reason, source=src)
            analysis = self.backend.compute(self.engine, after)
            effects = self._effects(before, after, edits)
            self.history.push(after)
            self._set_analysis(self.history.state, analysis)
            self.autosave()
            answer = {"state": self.state_view(), "analysis": self._analysis, "effects": effects}
            self._remember(request_id, answer)
        self._complete_later()
        return answer

    def _effects(self, before: dict, after: dict, edits: list[dict]) -> list | None:
        """Results in wells other than the edited ones that the edit changed (the engine's ``effects``)."""
        try:
            return self.backend.effects(self.engine, before, after, edits)
        except Exception:                                        # an optional addition of the engine
            return None

    def undo(self, base_rev: int | None = None, request_id: str | None = None) -> dict:
        return self._step("undo", base_rev, request_id)

    def redo(self, base_rev: int | None = None, request_id: str | None = None) -> dict:
        return self._step("redo", base_rev, request_id)

    def _step(self, which: str, base_rev, request_id) -> dict:
        with self.lock:
            self.require_ready()
            cached = self._check(base_rev, request_id)
            if cached is not None:
                return cached
            possible = self.history.can_undo if which == "undo" else self.history.can_redo
            if not possible:
                raise EditRejected(f"There is nothing to {which}.")
            state = self.history.undo() if which == "undo" else self.history.redo()
            self._set_analysis(state, self._analysis_of(state))
            self.autosave()
            answer = {"state": self.state_view(), "analysis": self._analysis}
            self._remember(request_id, answer)
        self._complete_later()
        return answer

    def preview_session(self, edits: list[dict]) -> dict:
        """Run the production edit batch without committing it, including automatic gates."""
        with self.lock:
            self.require_ready()
            try:
                batch = list(edits) + resolutions_for(edits, self._analysis or {})
                return self._apply_all(self._state, batch, source="assistant")["session"]
            except EditRejected as exc:
                raise ValueError(str(exc)) from exc

    def preview(self, edits: list[dict], base_rev: int | None = None) -> dict:
        with self.lock:
            self.require_ready()
            if base_rev is not None and int(base_rev) != self.rev:
                raise StaleRevision()
            result = None
            try:
                result = self.backend.preview(self.engine, self._state, edits)
            except (ValueError, KeyError, TypeError) as exc:
                raise EditRejected(f"The proposed change cannot be shown: {exc}") from exc
            effects = None
            if isinstance(result, dict) and "analysis" in result:
                analysis, changes, effects = result["analysis"], result.get("changes"), result.get("effects")
            else:
                after = self._apply_all(self._state, edits)
                analysis = self.backend.compute(self.engine, after)
                changes = None
                effects = self._effects(self._state, after, edits)
            if changes is None:
                changes = changes_between(self._analysis or {}, analysis, limit=1000)
            analysis = dict(analysis)
            analysis["rev"] = self.rev
            analysis["preview"] = True
            return {"analysis": analysis, "changes": changes, "effects": effects, "base_rev": self.rev}

    def figure(self, kind: str, fmt: str = "png", **args) -> bytes:
        """A figure of the session. ``preview_edits`` draws the result of proposed edits beside the present one."""
        preview_edits = args.pop("preview_edits", None)
        preview = self.preview(preview_edits)["analysis"] if preview_edits else args.pop("preview", None)
        args = {k: v for k, v in args.items() if v not in (None, "")}
        analysis = self.completed_analysis()
        with self.lock:
            self.require_ready()
            state, engine, rev = self._state, self.engine, self.rev
            if analysis.get("rev") != rev:
                analysis = self._analysis
        key = None
        if preview is None:
            try:
                key = (rev, kind, fmt, json.dumps(args, sort_keys=True, default=str))
            except (TypeError, ValueError):
                key = None
            if key is not None and key in self._figures:
                return self._figures[key]
        with FIGURE_LOCK:
            data = self.backend.figure(kind, fmt, state, analysis, engine, preview=preview, **args)
        if key is not None:
            self._figures[key] = data
            while len(self._figures) > 32:
                self._figures.popitem(last=False)
        return data

    def gate_counts(self, tightness: float) -> dict | None:
        """Ovals and gated beads per well at another tightness, or None when a newer request has replaced this one."""
        with self.lock:
            self.require_ready()
            self._counts_gen += 1
            gen, state = self._counts_gen, self._state
        with self._counts_lock:
            if gen != self._counts_gen:
                return None
            raw = self.backend.gate_counts(self.engine, state, tightness)
        if gen != self._counts_gen:
            return None
        keys = ("cx", "cy", "rx", "ry", "angle")
        ovals = {c: {k: g.get(k) for k in keys} for c, g in (raw.get("gates") or {}).items() if isinstance(g, dict)}
        return {"rev": int(state.get("rev", 0)), "tightness": raw.get("tightness", tightness),
                "wells": raw.get("counts") or {}, "ovals": ovals, "current": raw.get("current") or {}}

    def assistant_records(self) -> list[dict]:
        """Include sends awaiting a reply or a decision about a further request."""
        with self.lock:
            return [*self.assistant_log, *self._assistant_pending.values()]

    def record_assistant_request(self, entry: dict) -> None:
        with self.lock:
            self._assistant_pending[entry["id"]] = entry
            self.autosave()

    def append_assistant(self, entry: dict) -> None:
        with self.lock:
            e = dict(entry)
            e.setdefault("when", now_iso())
            self._assistant_pending.pop(e.get("id"), None)
            self.assistant_log.append(e)
            self.autosave()

    # ---------------------------------------------------------------- saving
    def document(self) -> dict:
        """The saved form of the session, readable by the engine's ``session.load``, with the Assistant's log."""
        with self.lock:
            doc = self.backend.history_document(self.history)
            doc["assistant"] = self.assistant_records()
            doc["assistant_summary"] = assistant_summary(doc["assistant"])
            doc["server"] = {"id": self.id, "name": self.name, "source": self.source, "folder": self.folder,
                             "created": self.created, "modified": self.modified,
                             "software": f"{APP_NAME} {version()}".strip()}
            return doc

    def autosave(self):
        """Save the session in the background; the last state always reaches the disk."""
        if self.history is None:
            return
        self.modified = now_iso()
        self._saver.request()

    def save_now(self) -> None:
        if self.history is None:
            return
        doc = self.document()
        meta = self.meta()
        try:
            atomic_write(self.dir / "session.json", dumps(doc))
            atomic_write(self.dir / "meta.json", dumps(meta))
        except OSError as exc:
            self.progress.message = f"The session could not be saved: {exc}"

    def meta(self) -> dict:
        a = self._analysis or {}
        wells = [w for w in a.get("wells") or [] if w.get("type") not in ("empty", None)]
        return {"id": self.id, "name": self.name, "source": self.source, "folder": self.folder,
                "created": self.created, "modified": self.modified, "n_files": len(self.files),
                "n_wells": len(wells), "n_analytes": len(a.get("beads") or []),
                "open_items": sum(1 for r in a.get("review") or [] if not r.get("resolved"))}

    # ---------------------------------------------------------------- exports
    def info(self) -> dict:
        from ..export.workbook import collect_info
        return collect_info(self._state or {}, version=version(), assistant=self.assistant_records())


class Saver:
    """Writes a session to disk in a background thread, coalescing requests that arrive while it writes."""

    def __init__(self, session: Session):
        self.session = session
        self.event = threading.Event()
        self.thread: threading.Thread | None = None
        self.lock = threading.Lock()
        self.idle = threading.Event()
        self.idle.set()

    def request(self):
        with self.lock:
            self.idle.clear()
            self.event.set()
            if self.thread is None or not self.thread.is_alive():
                self.thread = threading.Thread(target=self._run, name=f"save-{self.session.id}", daemon=True)
                self.thread.start()

    def _run(self):
        while True:
            self.event.wait(timeout=30)
            with self.lock:
                if not self.event.is_set():
                    self.idle.set()
                    self.thread = None
                    return
                self.event.clear()
            self.session.save_now()

    def flush(self, timeout: float = 30) -> bool:
        """Wait until every requested save has reached the disk."""
        deadline = time.time() + timeout
        while time.time() < deadline:
            if self.idle.is_set():
                return True
            time.sleep(0.02)
        return False


def collapse_batch(before: dict, after: dict, *, by: str, reason: str, source: str) -> dict:
    """One batch of edits is one revision and one entry of the decision log.

    The engine applies the edits of a batch one after the other, each with its own revision and log entry, and may
    add an automatic step (gates derived for a new panel). The state after the batch therefore keeps the engine's
    result but receives the revision ``before + 1`` and a single log entry that lists every edit (``edits``), the
    summaries of all steps, the values before the batch and after it, and the steps themselves (``steps``).
    """
    old_log = list(before.get("log") or [])
    new = [e for e in list(after.get("log") or [])[len(old_log):] if isinstance(e, dict)]
    rev = int(before.get("rev", 0)) + 1
    if len(new) <= 1 and int(after.get("rev", 0)) == rev:
        return after
    first_before: dict = {}
    last_after: dict = {}
    for e in new:
        for k, v in (e.get("before") or {}).items():
            first_before.setdefault(k, v)
        for k, v in (e.get("after") or {}).items():
            last_after[k] = v
    keys = [k for k in dict.fromkeys([*first_before, *last_after]) if first_before.get(k) != last_after.get(k)]
    entry = {"rev": rev, "at": new[0].get("at") if new else now_iso(), "by": by, "source": source, "reason": reason,
             "edit": new[0].get("edit") if new else None, "edits": [e.get("edit") for e in new],
             "summary": " ".join(str(e.get("summary")) for e in new if e.get("summary")),
             "before": {k: first_before.get(k) for k in keys}, "after": {k: last_after.get(k) for k in keys},
             "steps": [{"edit": e.get("edit"), "summary": e.get("summary"), "by": e.get("by"), "source": e.get("source")}
                       for e in new]}
    out = dict(after)
    out["rev"] = rev
    out["log"] = old_log + [entry]
    return out


def resolutions_for(edits: list[dict], analysis: dict, reason: str = "") -> list[dict]:
    """``resolve_item`` edits for the open review items whose proposed action the edits carry out.

    An operator who leaves a standard out from the curve view, rather than with the button of its review item,
    has made the same decision; it is logged as a resolution of that item, in the same step, so that it is undone
    together with the edit.
    """
    from ..export.workbook import edit_matches
    already = {e.get("item") for e in edits if e.get("type") == "resolve_item"}
    out = []
    for item in analysis.get("review") or []:
        if item.get("resolved") or item.get("id") in already or not item.get("id"):
            continue
        for action in item.get("actions") or []:
            if any(edit_matches(e, action.get("edit")) for e in edits):
                out.append({"type": "resolve_item", "item": item["id"],
                            "resolution": action.get("label") or "the proposed action was carried out",
                            "note": reason or ""})
                already.add(item["id"])
                break
    return out


def stages(state: dict, analysis: dict) -> dict:
    """State of the five steps: "todo" (nothing to show yet), "attention" (open items) or "ready"."""
    review = analysis.get("review") or []
    open_items: dict[str, int] = {}
    for r in review:
        if not r.get("resolved") and r.get("severity") in ("decide", "look"):
            st = str(r.get("stage") or "")
            open_items[st] = open_items.get(st, 0) + 1
    wells = analysis.get("wells") or []
    has_std = any(w.get("type") == "standard" for w in wells)
    has_samples = any(w.get("type") in ("sample", "control") for w in wells)
    curves = analysis.get("curves") or {}

    def s(name, todo):
        return "todo" if todo else ("attention" if open_items.get(name) else "ready")

    return {"plate": s("plate", not wells or not has_std), "gates": s("gates", not wells),
            "signals": s("signals", not (analysis.get("signals") or {}).get("rows")),
            "curves": s("curves", not curves), "results": s("results", not curves or not has_samples)}


def changes_between(before: dict, after: dict, limit: int | None = None) -> list[dict]:
    """Concentrations that differ between two analyses: per well and analyte, and per sample and analyte."""
    def rows(block):
        cols = (block or {}).get("columns") or []
        for r in (block or {}).get("rows") or []:
            yield dict(r) if isinstance(r, dict) else dict(zip(cols, r))

    out = []
    for kind, block, key in (("well", "concentrations", "well"), ("sample", "summary", "key")):
        b = {(r.get(key), r.get("bead")): r for r in rows(before.get(block))}
        for r in rows(after.get(block)):
            k = (r.get(key), r.get("bead"))
            old = b.get(k)
            if old is None:
                continue
            v0, v1 = _num(old.get("in_well")), _num(r.get("in_well"))
            st0, st1 = old.get("status"), r.get("status")
            pct = None
            if v0 is not None and v1 is not None and v0 != 0:
                pct = 100.0 * (v1 - v0) / abs(v0)
            changed = st0 != st1 or (pct is not None and abs(pct) >= 0.5) or ((v0 is None) != (v1 is None))
            if changed:
                out.append({kind: k[0], "bead": k[1], "before": v0, "after": v1, "pct": pct,
                            "adjusted_before": _num(old.get("adjusted")), "adjusted_after": _num(r.get("adjusted")),
                            "status_before": st0, "status_after": st1})
    out.sort(key=lambda c: (0 if c["status_before"] != c["status_after"] else 1, -abs(c["pct"] or 0)))
    return out if limit is None else out[:limit]


def _num(v):
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None


# --------------------------------------------------------------------------------------------------------------
# All sessions
# --------------------------------------------------------------------------------------------------------------
class SessionStore:
    """The sessions of this launch, and the saved sessions in the sessions folder."""

    def __init__(self, root: Path, backend: Backend | None = None):
        self.root = Path(root)
        self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
        with contextlib.suppress(OSError):
            os.chmod(self.root, 0o700)                         # sessions are readable by the user only
        self.backend = backend or Backend()
        self._open: dict[str, Session] = {}
        self._lock = threading.Lock()

    def get(self, session_id: str) -> Session | None:
        """The open session with this identifier, or None (the interface used by the Assistant)."""
        return self._open.get(session_id)

    def new_id(self) -> str:
        return _dt.datetime.now().strftime("%Y%m%d-%H%M%S-") + secrets.token_hex(3)

    def create(self, name: str, source: str, folder: str | None, sid: str | None = None) -> Session:
        with self._lock:
            sid = sid or self.new_id()
            s = Session(self, sid, name, source, folder)
            # Ask for a private directory at creation. A later chmod cannot
            # set the Windows access list inherited by the session files.
            s.dir.mkdir(mode=0o700, parents=True, exist_ok=True)
            with contextlib.suppress(OSError):
                os.chmod(s.dir, 0o700)                         # only the user can read a session
            self._open[sid] = s
            return s

    def saved_path(self, sid: str) -> Path:
        if not ID_RE.match(sid):
            raise KeyError(sid)
        return safe_join(self.root, sid, "session.json")

    def recent(self) -> list[dict]:
        out = []
        seen = set()
        for sid, s in list(self._open.items()):
            m = s.meta() if s._state is not None else {"id": sid, "name": s.name, "source": s.source,
                                                       "folder": s.folder, "created": s.created,
                                                       "modified": s.modified}
            m.update({"open": True, "status": s.progress.status,
                      "folder_found": bool(s.folder) and Path(s.folder).is_dir()})
            out.append(m)
            seen.add(sid)
        try:
            entries = list(os.scandir(self.root))
        except OSError:
            entries = []
        for e in entries:
            if e.name in seen or not e.is_dir() or not ID_RE.match(e.name):
                continue
            meta = Path(e.path) / "meta.json"
            try:
                m = json.loads(meta.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            m.update({"id": e.name, "open": False, "status": "saved",
                      "folder_found": bool(m.get("folder")) and Path(m["folder"]).is_dir()})
            out.append(m)
        out.sort(key=lambda m: m.get("modified") or "", reverse=True)
        return out

    def delete(self, sid: str) -> bool:
        with self._lock:
            s = self._open.pop(sid, None)
        d = safe_join(self.root, sid)
        existed = s is not None or d.exists()
        if d.exists() and d.is_dir() and is_within(self.root, d) and d != self.root.resolve():
            shutil.rmtree(d, ignore_errors=True)
        return existed


# --------------------------------------------------------------------------------------------------------------
# Pages
# --------------------------------------------------------------------------------------------------------------
PAGE_CSS = ("body{font-family:system-ui,-apple-system,'Segoe UI',sans-serif;max-width:36em;margin:12vh auto;"
            "padding:0 1.2em;color:#1c232b;line-height:1.5}h1{font-size:1.4em}code{font-size:.95em}")


def _page(title: str, body: str, refresh: str | None = None) -> str:
    meta = f'<meta http-equiv="refresh" content="0;url={refresh}">' if refresh else ""
    return (f'<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">{meta}<title>{title}</title>'
            f'<link rel="icon" href="/favicon.svg" type="image/svg+xml">'
            f'<style>{PAGE_CSS}</style></head><body>{body}</body></html>')


NO_INTERFACE_PAGE = _page(APP_NAME, "<h1>LegendPlex Analyzer</h1><p>The server is running, but the files of the "
                                    "browser interface were not found next to it.</p>")


# --------------------------------------------------------------------------------------------------------------
# The application
# --------------------------------------------------------------------------------------------------------------
def create_app(sessions_dir: str | os.PathLike | None = None, *, token: str | None = None, port: int | None = None,
               backend: Backend | None = None, web_dir: str | os.PathLike | None = None) -> FastAPI:
    """Build the application. ``port`` restricts the accepted Host header to that port."""
    security = SecurityConfig(port=port) if token is None else SecurityConfig(token=token, port=port)
    store = SessionStore(Path(sessions_dir) if sessions_dir else default_sessions_dir(), backend)
    web = Path(web_dir) if web_dir else WEB_DIR

    app = FastAPI(title=APP_NAME, docs_url=None, redoc_url=None, openapi_url=None)
    app.state.sessions = store
    app.state.security = security
    app.state.assistant_error = None
    app.add_middleware(SecurityMiddleware, config=security)

    api = APIRouter(prefix="/api")

    def handle(sid: str) -> Session | JSON:
        if not ID_RE.match(sid):
            return problem(404, "There is no session with this identifier.")
        s = store.get(sid)
        if s is None:
            return problem(404, "This session is not open. Open it from the list of recent sessions.")
        return s

    def guarded(s: Session, fn, *args, **kwargs):
        """Run a session method and translate its exceptions into answers."""
        try:
            return JSON(fn(*args, **kwargs))
        except NotReady:
            return problem(409, "The session is still being prepared." if s.progress.status == "loading"
                           else "The session could not be prepared.", progress=s.progress.as_dict())
        except StaleRevision:
            return problem(409, "The analysis has changed since this view was drawn. It has been brought up to "
                                "date; please repeat the action if it is still wanted.", state=s.state_view(),
                           stale=True)
        except EditRejected as exc:
            return problem(422, str(exc))

    # ---------------------------------------------------------------- access
    @api.post("/access")
    async def access(request: Request):
        """Exchange the one-use code of the printed address for the token of this launch."""
        try:
            body = await request.json()
        except ValueError:
            body = {}
        code = body.get("code") if isinstance(body, dict) else None
        if not security.use_code(code):
            return problem(403, "This address has been used already or is not valid. Press Enter in the terminal "
                                "where LegendPlex Analyzer runs, and open the new address it prints.")
        return JSON({"token": security.token})

    # ---------------------------------------------------------------- general
    @api.get("/health")
    def health():
        return JSON({"ok": True, "application": APP_NAME, "version": version(), "time": now_iso(),
                     "sessions_folder": str(store.root), "assistant": app.state.assistant_error is None,
                     "assistant_error": app.state.assistant_error, "python": platform.python_version()})

    @api.get("/panels")
    def panels():
        try:
            return JSON({"panels": store.backend.panels_library()})
        except Exception as exc:
            return problem(500, f"The panel library could not be read: {exc}")

    @api.post("/panels/import")
    async def panel_import(request: Request):
        return await _single_upload(request, lambda p, form: store.backend.read_panel(p), "panel")

    @api.post("/panels/certificate")
    async def panel_certificate(request: Request):
        """Read the top concentrations copied from the certificate of a kit: ``{"text", "panel"}`` (text at most
        100 kB) gives the engine's matches, unmatched lines, beads without a line and errors; nothing is changed."""
        try:
            body = await request.json()
        except ValueError:
            body = None
        if not isinstance(body, dict) or not isinstance(body.get("text"), str) or not isinstance(body.get("panel"), dict):
            return problem(400, "Send the copied text under “text” and the panel under “panel”.")
        if len(body["text"].encode("utf-8")) > MAX_CERTIFICATE:
            return problem(413, f"The copied text is longer than {MAX_CERTIFICATE // 1024} kB; copy only the table "
                                "of the certificate.")
        import anyio
        try:
            result = await anyio.to_thread.run_sync(store.backend.read_certificate, body["text"], body["panel"])
        except (ValueError, KeyError, TypeError) as exc:
            return problem(422, f"The text could not be read: {exc}")
        return JSON(result)

    @api.get("/plate/presets")
    def presets():
        return JSON({"presets": store.backend.plate_presets()})

    @api.post("/plate/layout")
    async def layout_import(request: Request):
        """Read a plate map. Answer: ``wells``; ``plan``, one entry per column of the file in its order:
        ``{"index", "column" (the heading exactly as in the file), "field" (or null when the column is not used)}``;
        ``columns`` (the same, keyed by the normalised heading); ``notes``; and ``fields`` (the fields a column can be
        given). To correct the reading, send the same file again with the form field ``mapping``: a JSON object from
        the exact heading to a field (or null to leave the column out); ``levels`` gives the number of standard
        levels when it is not 8."""
        def read(p, form):
            mapping = form.get("mapping")
            try:
                mapping = json.loads(mapping) if isinstance(mapping, str) and mapping.strip() else None
            except ValueError:
                raise ValueError("The corrected assignment of the columns (mapping) is not valid JSON.") from None
            levels = form.get("levels")
            levels = (int(store.backend.read_number(levels, "The number of standard levels"))
                      if isinstance(levels, str) and levels.strip() else None)
            return store.backend.read_layout(p, levels=levels, mapping=mapping)
        return await _single_upload(request, read, "wells")

    async def _single_upload(request: Request, reader, key: str):
        form = await request.form(max_files=1, max_fields=10)
        up = form.get("file")
        if up is None or not hasattr(up, "read"):
            return problem(400, "Send the file in the form field “file”.")
        name = safe_filename(getattr(up, "filename", "") or "upload")
        with tempfile.TemporaryDirectory(prefix="lpa-") as tmp:
            p = safe_join(tmp, name)
            try:
                await write_upload(up, p, security.limits.upload_file)
            except ValueError as exc:
                return problem(413, str(exc))
            try:
                result = reader(p, form)
            except Exception as exc:
                return problem(422, f"The file “{name}” could not be read: {exc}")
        return JSON(result if isinstance(result, dict) and key in result else {key: result})

    @api.post("/numbers")
    async def numbers(request: Request):
        """Read typed numbers as the engine reads them: ``{"texts": [...], "what"?}`` (at most 200) gives
        ``{"values": [...], "errors": [...]}``, with null and the engine's message for a text that is not a number
        or can be read in more than one way."""
        try:
            body = await request.json()
        except ValueError:
            body = None
        texts = body.get("texts") if isinstance(body, dict) else None
        if not isinstance(texts, list):
            return problem(400, "Send the texts to read as a list under “texts”.")
        if len(texts) > MAX_NUMBERS:
            return problem(413, f"At most {MAX_NUMBERS} numbers can be read at once.")
        what = str(body.get("what") or "The number")[:100]
        values, errors = [], []
        for t in texts:
            try:
                values.append(store.backend.read_number(t, what))
                errors.append(None)
            except (ValueError, TypeError) as exc:
                values.append(None)
                errors.append(str(exc))
        return JSON({"values": values, "errors": errors})

    @api.get("/fs")
    def fs(path: str = ""):
        return JSON(list_folder(path))

    # ---------------------------------------------------------------- sessions
    @api.get("/sessions")
    def sessions():
        return JSON({"sessions": store.recent(), "folder": str(store.root)})

    @api.post("/sessions")
    async def create_session(request: Request):
        try:
            body = await request.json()
        except ValueError:
            return problem(400, "The request must be a JSON object.")
        if not isinstance(body, dict):
            return problem(400, "The request must be a JSON object.")
        wait = request.query_params.get("wait", "").lower() in ("1", "true", "yes")
        source = body.get("source")
        name = str(body.get("name") or "").strip()[:200]
        if source == "demo":
            s = store.create(name or "Demonstration plate", "demo", None)
            s.start(s.load_demo, name or None)
        elif source == "folder":
            path = str(body.get("path") or "").strip()
            folder = Path(path).expanduser()
            if not path or not folder.is_dir():
                return problem(400, f"The folder “{path}” does not exist or cannot be read.")
            n = fcs_count(folder)
            if n == 0 and not any(p.suffix.lower() == ".csv" for p in folder.iterdir() if p.is_file()):
                return problem(400, f"The folder “{folder}” holds no FCS files.")
            name = name or session_name(folder)
            s = store.create(name, "folder", str(folder.resolve()))
            s.start(s.load_folder, str(folder.resolve()), name)
        elif source in ("saved", "session_file"):
            answer = await _reopen(body, source)
            if not isinstance(answer, Session):
                return answer
            s = answer
        else:
            return problem(400, "The source must be “folder”, “demo”, “saved” or “session_file”.")
        return await _answer_created(s, wait)

    async def _answer_created(s: Session, wait: bool):
        if wait and s.thread is not None:
            import anyio
            await anyio.to_thread.run_sync(s.thread.join, 900)
            if s.progress.status == "ready":
                return JSON({"id": s.id, "name": s.name, "status": "ready", "state": s.state_view()}, status_code=201)
            extra = s.progress.extra
            if extra.get("need") == "folder":                     # files changed after the quick check
                return problem(409, s.progress.error or "The raw files differ from those that were analysed.",
                               id=s.id, need="folder", folder=s.folder, missing=extra.get("missing") or [],
                               different=extra.get("different") or [], choices=extra.get("choices"),
                               new_session=extra.get("new_session"))
            return problem(500, s.progress.error or "The session could not be prepared.", id=s.id,
                           progress=s.progress.as_dict())
        return JSON({"id": s.id, "name": s.name, "status": s.progress.status, "progress": s.progress.as_dict()},
                    status_code=202 if s.progress.status == "loading" else 200)

    async def _reopen(body: dict, source: str):
        """Open a saved session. The file is read only through the engine's validation (every state of its history
        included); a session without checksums of its raw files is refused; the raw files are checked again even
        when the session is still open in memory."""
        import anyio
        if source == "saved":
            sid = str(body.get("id") or "")
            if not ID_RE.match(sid):
                return problem(404, "There is no saved session with this identifier.")
            existing = store.get(sid)
            if existing is not None and existing.progress.status == "loading":
                return existing
            if existing is not None and existing.progress.status == "ready":
                folder = str(body.get("path") or existing.folder or "")
                check = await anyio.to_thread.run_sync(verify_folder, folder, existing.files)
                if check is not None:
                    return changed_answer(check, folder)
                if Path(folder).resolve() == Path(existing.folder or "").resolve():
                    return existing
                existing.save_now()                             # reopen from the saved file with the new folder
            doc_path = store.saved_path(sid)
        else:
            doc_path = Path(str(body.get("path") or "")).expanduser()
            sid = None
        try:
            data = json.loads(doc_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return problem(404, f"The session file “{doc_path}” could not be read.")
        if not str(data.get("format", "")).startswith(SESSION_FORMAT) or not isinstance(data.get("state"), dict):
            return problem(422, "This file is not a session of LegendPlex Analyzer.")
        current = getattr(store.backend.session, "FORMAT", None)
        if current and data.get("format") != current:
            return problem(422, "This session was saved by another version of LegendPlex Analyzer and cannot be "
                                "opened by this one. Open the folder of raw files again to start a new session.",
                           format=data.get("format"), expected=current)
        try:
            history = await anyio.to_thread.run_sync(store.backend.load, doc_path)
        except (ValueError, KeyError, TypeError) as exc:
            return problem(422, f"The session file is not valid and was not opened: {exc}")
        state = history.state
        files = files_of(state)
        unchecked = [f.get("file") for f in files if not f.get("sha256")]
        if not files or unchecked:
            return problem(422, "This session records no checksums for "
                                + (f"the raw files {_names(unchecked)}" if unchecked else "its raw files")
                                + ", so it cannot be shown that the files are the ones analysed. Open the folder of "
                                  "raw files as a new session.")
        server = data.get("server") or {}
        recorded = server.get("folder") or ((state.get("session") or {}).get("source") or {}).get("path") or ""
        folder = str((body.get("path") if source == "saved" else body.get("folder")) or recorded)
        check = await anyio.to_thread.run_sync(verify_folder, folder, files)
        if check is not None:
            return changed_answer(check, folder or recorded)
        sid = sid or store.new_id()
        store._open.pop(sid, None)
        s = store.create(server.get("name") or (state.get("session") or {}).get("name") or "Session",
                         server.get("source") or "folder", folder, sid=sid)
        s.start(s.load_saved, data, folder, history)
        return s

    @api.post("/sessions/upload")
    async def upload(request: Request):
        lim = security.limits
        form = await request.form(max_files=lim.upload_files, max_fields=50)
        uploads = [v for k, v in form.multi_items() if hasattr(v, "read")]
        if not uploads:
            return problem(400, "No files were sent.")
        name = str(form.get("name") or "").strip()[:200] or "Uploaded plate"
        s = store.create(name, "upload", None)
        raw = s.dir / "raw"
        raw.mkdir(mode=0o700, parents=True, exist_ok=True)
        with contextlib.suppress(OSError):
            os.chmod(raw, 0o700)
        taken: list[str] = []
        total = 0
        try:
            for up in uploads:
                fname = safe_filename(getattr(up, "filename", "") or "file.fcs")
                if not fname.lower().endswith((".fcs", ".lmd", ".csv", ".xlsx", ".yaml", ".yml", ".txt")):
                    continue
                fname = unique_name(raw, fname, taken)
                taken.append(fname)
                dest = safe_join(raw, fname)
                total += await write_upload(up, dest, min(lim.upload_file, lim.upload_total - total))
        except (ValueError, PermissionError) as exc:
            store.delete(s.id)
            return problem(413 if isinstance(exc, ValueError) else 400, str(exc))
        if not taken:
            store.delete(s.id)
            return problem(400, "None of the files sent is an FCS file or an event table.")
        s.folder = str(raw)
        s.start(s.load_folder, str(raw), name)
        wait = request.query_params.get("wait", "").lower() in ("1", "true", "yes")
        return await _answer_created(s, wait)

    @api.delete("/sessions/{sid}")
    def delete_session(sid: str):
        if not ID_RE.match(sid):
            return problem(404, "There is no session with this identifier.")
        if not store.delete(sid):
            return problem(404, "There is no session with this identifier.")
        return JSON({"deleted": sid})

    @api.get("/sessions/{sid}/progress")
    def progress(sid: str):
        s = handle(sid)
        if isinstance(s, JSON):
            return s
        return JSON({"id": s.id, **s.progress.as_dict()})

    @api.get("/sessions/{sid}/state")
    def get_state(sid: str):
        s = handle(sid)
        return s if isinstance(s, JSON) else guarded(s, s.state)

    @api.get("/sessions/{sid}/analysis")
    def get_analysis(sid: str, complete: bool = False, timeout: float = 120.0):
        s = handle(sid)
        if isinstance(s, JSON):
            return s
        if complete:
            return guarded(s, s.wait_complete, max(0.0, min(300.0, timeout)))
        return guarded(s, s.current_analysis)

    async def _body(request: Request) -> dict:
        try:
            body = await request.json()
        except ValueError:
            body = {}
        return body if isinstance(body, dict) else {}

    def _edits(body: dict) -> list[dict] | JSON:
        edits = body.get("edits")
        if isinstance(edits, dict):
            edits = [edits]
        if not isinstance(edits, list) or not edits:
            return problem(400, "Send the changes as a list under “edits”.")
        if len(edits) > MAX_EDITS:
            return problem(413, f"At most {MAX_EDITS} changes can be sent at once.")
        if not all(isinstance(e, dict) and isinstance(e.get("type"), str) for e in edits):
            return problem(400, "Every change must be an object with a “type”.")
        return edits

    def _rev(body: dict):
        v = body.get("base_rev")
        try:
            return None if v is None else int(v)
        except (TypeError, ValueError):
            return None

    @api.post("/sessions/{sid}/edits")
    async def post_edits(sid: str, request: Request):
        s = handle(sid)
        if isinstance(s, JSON):
            return s
        body = await _body(request)
        edits = _edits(body)
        if isinstance(edits, JSON):
            return edits
        import anyio
        return await anyio.to_thread.run_sync(lambda: guarded(
            s, s.apply, edits, by=str(body.get("by") or ""), reason=str(body.get("reason") or ""),
            source=str(body.get("source") or "operator"), base_rev=_rev(body),
            request_id=str(body["request_id"]) if body.get("request_id") else None))

    @api.post("/sessions/{sid}/undo")
    async def post_undo(sid: str, request: Request):
        s = handle(sid)
        if isinstance(s, JSON):
            return s
        body = await _body(request)
        import anyio
        return await anyio.to_thread.run_sync(lambda: guarded(
            s, s.undo, _rev(body), str(body["request_id"]) if body.get("request_id") else None))

    @api.post("/sessions/{sid}/redo")
    async def post_redo(sid: str, request: Request):
        s = handle(sid)
        if isinstance(s, JSON):
            return s
        body = await _body(request)
        import anyio
        return await anyio.to_thread.run_sync(lambda: guarded(
            s, s.redo, _rev(body), str(body["request_id"]) if body.get("request_id") else None))

    @api.post("/sessions/{sid}/preview")
    async def post_preview(sid: str, request: Request):
        s = handle(sid)
        if isinstance(s, JSON):
            return s
        body = await _body(request)
        edits = _edits(body)
        if isinstance(edits, JSON):
            return edits
        import anyio
        return await anyio.to_thread.run_sync(lambda: guarded(s, s.preview, edits, _rev(body)))

    # ---------------------------------------------------------------- events and pictures
    def _ready(s: Session):
        if s.progress.status != "ready" or s._state is None:
            return problem(409, "The session is still being prepared.", progress=s.progress.as_dict())
        return None

    @api.get("/sessions/{sid}/events")
    def get_events(sid: str, wells: str = "*", max: int | None = None):   # noqa: A002 - name from the specification
        s = handle(sid)
        if isinstance(s, JSON):
            return s
        if (r := _ready(s)) is not None:
            return r
        names = None if wells.strip() in ("", "*") else [w.strip().upper() for w in re.split(r"[,|;\s]+", wells) if w.strip()]
        if names is not None and not all(re.match(r"^[A-P]\d{1,2}$", w) for w in names):
            return problem(400, "Wells are named by row letter and column number, for example C4.")
        default = 50000 if names is not None and len(names) == 1 else 6000
        n_max = max_events(max, default)
        with s.lock:
            result = s.backend.events(s.engine, s._state, names, n_max)
        if isinstance(result, tuple) and len(result) == 2 and isinstance(result[0], dict):
            data = frames.events_frame(to_jsonable(result[0]), result[1])
        else:
            data = frames.events_frame_from_arrays(result)
        return Response(data, media_type="application/octet-stream")

    @api.get("/sessions/{sid}/gate_counts")
    def get_gate_counts(sid: str, tightness: float):
        s = handle(sid)
        if isinstance(s, JSON):
            return s
        if (r := _ready(s)) is not None:
            return r
        if not (0.01 <= tightness <= 0.95):
            return problem(400, "The tightness must lie between 0.01 and 0.95.")
        try:
            result = s.gate_counts(tightness)
        except NotReady:
            return problem(409, "The session is still being prepared.", progress=s.progress.as_dict())
        if result is None:
            return problem(409, "A newer request for gate counts has replaced this one.", superseded=True)
        return JSON(result)

    @api.get("/sessions/{sid}/ridges")
    def get_ridges(sid: str, bead: str):
        s = handle(sid)
        if isinstance(s, JSON):
            return s
        if (r := _ready(s)) is not None:
            return r
        with s.lock:
            try:
                data = s.backend.ridges(s.engine, s._state, bead)
            except KeyError:
                return problem(404, f"There is no bead “{bead}” in the panel.")
        return JSON(data)

    @api.get("/sessions/{sid}/figure/{name}")
    def get_figure(sid: str, name: str, request: Request):
        s = handle(sid)
        if isinstance(s, JSON):
            return s
        if (r := _ready(s)) is not None:
            return r
        m = re.match(r"^(gates|contact_sheet|curve|curves|results)\.(png|svg|pdf)$", name)
        if not m:
            return problem(404, "Figures are gates, contact_sheet, curve, curves or results, as png, svg or pdf.")
        kind, fmt = m.groups()
        args = {k: v for k, v in request.query_params.items() if k in ("well", "bead", "theme", "set", "size", "dpi")}
        try:
            data = s.figure(kind, fmt, **args)
        except (KeyError, LookupError, ValueError) as exc:
            return problem(404, f"The figure could not be drawn: {exc}")
        return Response(data, media_type=MEDIA[fmt], headers={"content-security-policy": DOCUMENT_CSP})

    # ---------------------------------------------------------------- exports
    @api.get("/sessions/{sid}/export/{name}")
    def export(sid: str, name: str, download: bool = False):
        s = handle(sid)
        if isinstance(s, JSON):
            return s
        if (r := _ready(s)) is not None:
            return r
        try:
            data, media, filename = build_export(s, name)
        except LookupError:
            return problem(404, "Exports are results.xlsx, results.csv, results_wide.csv, "
                                "results_wide_in_well.csv, report.html, session.json, bundle.zip, layout.csv and "
                                "panel.yaml.")
        if download and name.endswith(".csv"):
            data = spreadsheet_csv(data)
        disposition = "inline" if (name == "report.html" and not download) else "attachment"
        return Response(data, media_type=media, headers={
            "content-disposition": f"{disposition}; filename*=UTF-8''{_quote(filename)}",
            "content-security-policy": DOCUMENT_CSP})

    app.include_router(api)

    # ---------------------------------------------------------------- the Assistant
    try:
        from ..assistant.routes import router as assistant_router
        app.include_router(assistant_router, prefix="/api")
    except Exception as exc:                                    # the application works without the Assistant
        app.state.assistant_error = f"{type(exc).__name__}: {exc}"

    # ---------------------------------------------------------------- pages
    @app.get("/", include_in_schema=False)
    def index():
        page = web / "index.html"
        if page.is_file():
            return FileResponse(page, media_type="text/html; charset=utf-8")
        return HTMLResponse(NO_INTERFACE_PAGE)

    @app.get("/favicon.svg", include_in_schema=False)
    def favicon_svg():
        return Response(FAVICON_SVG, media_type="image/svg+xml", headers={"cache-control": "max-age=86400"})

    @app.get("/favicon.ico", include_in_schema=False)
    def favicon_ico():
        data = favicon_ico_bytes()
        if data is None:
            return Response(FAVICON_SVG, media_type="image/svg+xml", headers={"cache-control": "max-age=86400"})
        return Response(data, media_type="image/x-icon", headers={"cache-control": "max-age=86400"})

    if web.is_dir():
        app.mount("/", StaticFiles(directory=str(web)), name="web")
    return app


MEDIA = {"png": "image/png", "svg": "image/svg+xml", "pdf": "application/pdf"}

#: Icon of the browser tab: two bead glyphs, a small bead (size class A) and a large bead (size class B), in the
#: identity red of the interface (the middle of the identity ramp, oklch(0.56 0.185 24)).
ICON_RED = "#ca363a"
FAVICON_SVG = (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 32">'
               f'<circle cx="8.5" cy="9" r="6" fill="{ICON_RED}"/>'
               f'<circle cx="20.5" cy="20" r="10.5" fill="{ICON_RED}"/></svg>')
_ICO: list[bytes | None] = []


def favicon_ico_bytes() -> bytes | None:
    """The tab icon as an ICO file (16, 32 and 48 pixels), drawn once; None if the imaging library is missing."""
    if _ICO:
        return _ICO[0]
    try:
        from PIL import Image, ImageDraw
    except ImportError:
        _ICO.append(None)
        return None
    big = 256
    img = Image.new("RGBA", (big, big), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    k = big / 32
    for cx, cy, r in ((8.5, 9, 6), (20.5, 20, 10.5)):
        d.ellipse([(cx - r) * k, (cy - r) * k, (cx + r) * k, (cy + r) * k], fill=ICON_RED)
    buf = io.BytesIO()
    img.save(buf, format="ICO", sizes=[(16, 16), (32, 32), (48, 48)])
    _ICO.append(buf.getvalue())
    return _ICO[0]


def _quote(s: str) -> str:
    from urllib.parse import quote
    return quote(s, safe="")


GENERIC_WORDS = ("raw fcs files", "raw fcs file", "raw fcs", "raw files", "raw data", "raw", "fcs files", "fcs file",
                 "fcs", "exports", "exported", "export", "data", "files", "results", "output", "acquisitions",
                 "acquisition", "plate data", "flow data")
#: cytometers whose names are often given to the folder of exported files
INSTRUMENTS = ("attune nxt", "attune", "cytoflex s", "cytoflex lx", "cytoflex", "facscanto ii", "facscanto", "canto ii",
               "canto", "lsrfortessa", "fortessa", "lsr ii", "lsrii", "facsverse", "verse", "facscalibur", "calibur",
               "facslyric", "lyric", "accuri c6", "accuri", "novocyte", "macsquant", "guava", "easycyte", "aurora",
               "northern lights", "cytek", "symphony", "facsymphony", "id7000", "sa3800", "celesta", "facscelesta",
               "melody", "facsmelody", "quanteon", "penteon", "zE5", "bd", "beckman", "agilent", "sony", "miltenyi")
_MONTHS = r"(jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*"
_DATE = re.compile(r"^(\d{4}[ ]?\d{1,2}[ ]?\d{1,2}|\d{1,2}[ ]\d{1,2}[ ]\d{2,4}|\d{6}|\d{8}|"
                   rf"\d{{1,2}}[ ]?{_MONTHS}[ ]?\d{{2,4}}|{_MONTHS}[ ]?\d{{1,2}}[ ]?\d{{2,4}}|\d{{4}}[ ]?{_MONTHS}[ ]?\d{{1,2}})$")


def generic_folder_name(name: str) -> bool:
    """True when a folder name says nothing about the plate: "Raw FCS files", "Raw FCS files - Attune NxT",
    "FCS", "Export 2", "Raw data", a bare date, an instrument name, or such words combined with a number or date."""
    words = re.sub(r"[\W_]+", " ", name).strip().lower()           # any punctuation or dash separates words
    if not words:
        return True
    rest = words
    changed = True
    while changed and rest:                                     # take generic words, numbers and dates off the front
        changed = False
        for w in sorted(GENERIC_WORDS + tuple(i.lower() for i in INSTRUMENTS), key=len, reverse=True):
            if rest == w or rest.startswith(w + " "):
                rest = rest[len(w):].strip()
                changed = True
                break
        m = re.match(r"^(\d+|v\d+|no \d+|#\d+)( |$)", rest)
        if m and not changed:
            rest = rest[m.end():].strip()
            changed = True
        if rest and not changed and _DATE.match(rest):
            rest, changed = "", True
        if rest and not changed:
            for k in range(len(rest.split()), 0, -1):            # a date at the front ("2026 12 16 attune")
                head = " ".join(rest.split()[:k])
                if _DATE.match(head):
                    rest, changed = " ".join(rest.split()[k:]), True
                    break
    return rest == ""


def session_name(folder: Path) -> str:
    """The name of a new session: the folder that holds the files, or the nearest folder above it whose name is not
    generic ("Raw FCS files - Attune NxT", "FCS", "Export 2", "Raw data", a bare date or an instrument name)."""
    folder = Path(folder).resolve()
    for p in (folder, *folder.parents):
        if p.name and not generic_folder_name(p.name):
            return p.name
    return folder.name or "Plate"


async def write_upload(up, dest: Path, limit: int) -> int:
    """Write an uploaded file in chunks, readable by the user only; refuse it when it exceeds ``limit`` bytes."""
    size = 0
    with open(dest, "wb") as f:
        with contextlib.suppress(OSError):
            os.chmod(dest, 0o600)
        while True:
            chunk = await up.read(1 << 20)
            if not chunk:
                break
            size += len(chunk)
            if size > limit:
                f.close()
                with contextlib.suppress(OSError):
                    os.unlink(dest)
                raise ValueError(f"The file “{dest.name}” exceeds the upload limit of {limit / 2 ** 20:,.0f} MiB.")
            f.write(chunk)
    return size


def max_events(value, default: int) -> int:
    try:
        v = int(value) if value is not None else default
    except (TypeError, ValueError):
        v = default
    return max(100, min(50000, v))


def build_export(s: Session, name: str) -> tuple[bytes, str, str]:
    from ..export import report, workbook
    analysis = s.completed_analysis()                       # exports always carry completed intervals
    with s.lock:
        state = s._state
        if analysis.get("rev") != s.rev:
            analysis = s.completed_analysis()
        info = s.info()
        if name == "bundle.zip":
            # Keep the session and its exports on the same snapshot during a long render.
            document = s.document()
    base = safe_filename(s.name or "plate", "plate")
    if name == "results.xlsx":
        return (workbook.build(state, analysis, info),
                "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", f"{base} results.xlsx")
    if name == "results.csv":
        return workbook.results_csv(state, analysis).encode("utf-8"), "text/csv; charset=utf-8", f"{base} results.csv"
    if name == "results_wide.csv":
        return (workbook.wide_csv(state, analysis, "adjusted").encode("utf-8"), "text/csv; charset=utf-8",
                f"{base} results for graphing, adjusted for dilution.csv")
    if name == "results_wide_in_well.csv":
        return (workbook.wide_csv(state, analysis, "in_well").encode("utf-8"), "text/csv; charset=utf-8",
                f"{base} results for graphing, in the well.csv")
    if name == "report.html":
        return (report.build(state, analysis, info, s.figure).encode("utf-8"), "text/html; charset=utf-8",
                f"{base} report.html")
    if name == "session.json":
        return dumps(s.document()), "application/json", f"{base} session.json"
    if name == "layout.csv":
        with tempfile.TemporaryDirectory(prefix="lpa-") as tmp:
            p = Path(tmp) / "layout.csv"
            s.backend.write_layout(state, p)
            text = workbook.protect_csv(p.read_text(encoding="utf-8-sig"))     # no cell can become a formula
            return text.encode("utf-8"), "text/csv; charset=utf-8", f"{base} plate layout.csv"
    if name == "panel.yaml":
        with tempfile.TemporaryDirectory(prefix="lpa-") as tmp:
            p = Path(tmp) / "panel.yaml"
            panel = ((state or {}).get("session") or {}).get("panel")
            if not panel:
                raise LookupError("panel")
            s.backend.write_panel(panel, p)
            return p.read_bytes(), "application/yaml", f"{base} panel.yaml"
    if name == "bundle.zip":
        return build_bundle(s, state, analysis, info, document), "application/zip", f"{base} results.zip"
    raise LookupError(name)


BUNDLE_README = """{name}

This folder holds the results of one LEGENDplex plate analysed with {software}, exported on {when}.

report.html                 The report: summary, concentrations, standard curves, gates of all wells, review
                            items, decision log, methods and the checksums of the raw files. It opens in any
                            web browser and prints to PDF.
results.xlsx                Workbook with the concentrations adjusted for dilution and in the well, every well,
                            the standard curves, the standards, the review items, the decisions and the settings.
results.csv                 One row per well and analyte, with both concentrations, their 95% intervals, the
                            status, the signal and the bead count. Censored results (below the limit of detection
                            or above the upper limit of quantification) have no number; the columns censoring,
                            in_well_bound and adjusted_bound give the bound.
results for graphing, adjusted for dilution.csv and results for graphing, in the well.csv
                            One row per sample and one column per analyte and replicate well, for graphing programs
                            such as GraphPad Prism; the file name and the first column say which concentration.
                            Censored results are empty cells.
layout.csv, panel.yaml      The plate map and the panel, which can be read again for another plate.
session.json                The complete session. Opened again in LegendPlex Analyzer together with the raw files,
                            it reproduces every number.
figures/                    The figures of the report, as PNG, SVG and PDF files.
"""


def spreadsheet_csv(data: bytes) -> bytes:
    """Give Excel UTF-8 identification and CRLF records, preserving newlines inside quoted fields."""
    source = io.StringIO(data.decode("utf-8-sig"), newline="")
    out = io.StringIO(newline="")
    csv.writer(out, dialect="excel").writerows(csv.reader(source))
    return out.getvalue().encode("utf-8-sig")


def build_bundle(s: Session, state, analysis, info, document) -> bytes:
    from ..export import report, workbook
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as z:
        z.writestr("README.txt", BUNDLE_README.format(name=info.get("name") or "Results",
                                                      software=f"{APP_NAME} {version()}".strip(),
                                                      when=info.get("exported", "")))
        z.writestr("report.html", report.build(state, analysis, info, s.figure))
        z.writestr("results.xlsx", workbook.build(state, analysis, info))
        for filename, text in (
            ("results.csv", workbook.results_csv(state, analysis)),
            ("results for graphing, adjusted for dilution.csv", workbook.wide_csv(state, analysis, "adjusted")),
            ("results for graphing, in the well.csv", workbook.wide_csv(state, analysis, "in_well")),
        ):
            z.writestr(filename, spreadsheet_csv(text.encode("utf-8")))
        z.writestr("session.json", dumps(document))
        for extra in ("layout.csv", "panel.yaml"):              # the plate map and the panel, to be read again
            try:
                data, _, _ = build_export(s, extra)
                z.writestr(extra, spreadsheet_csv(data) if extra.endswith(".csv") else data)
            except (LookupError, OSError, ValueError, KeyError):
                continue
        for kind, fmts in (("curves", ("svg", "pdf")), ("gates", ("png", "pdf")), ("contact_sheet", ("png",))):
            for fmt in fmts:
                try:
                    z.writestr(f"figures/{kind}.{fmt}", s.figure(kind, fmt))
                except Exception:
                    continue
    return buf.getvalue()


def changed_detail(missing: list, different: list) -> str:
    parts = []
    if missing:
        n = len(missing)
        parts.append(f"{n} of the raw files {'is' if n == 1 else 'are'} not in this folder ({_names(missing)})")
    if different:
        n = len(different)
        parts.append(f"{n} file{'' if n == 1 else 's'} {'differs' if n == 1 else 'differ'} from the files that were "
                     f"analysed ({_names(different)})")
    text = "; ".join(parts)
    return (text[:1].upper() + text[1:] + ". Choose the folder that holds the original files, or open the files "
            "of this folder as a new session.")


def _names(items: list, n: int = 6) -> str:
    items = [str(i) for i in items]
    return ", ".join(items[:n]) + (f" and {len(items) - n} more" if len(items) > n else "")


def verify_folder(folder: str, files: list[dict]) -> dict | None:
    """Check that ``folder`` holds the raw files of a saved session with their recorded checksums.

    Each file is looked up only inside ``folder``, by its recorded path relative to it (a path that would lead
    outside, also through a link, counts as missing). This is a quick check before the session is opened; the
    decisive comparison is made by the engine on the bytes it reads (see ``Backend.provider_for``). Returns None
    when everything matches, otherwise a description of what is missing or different.
    """
    if not folder or not Path(folder).is_dir():
        return {"detail": "The raw files of this session are no longer in the folder where they were. Choose the "
                          "folder that now holds them.", "missing": [f.get("file") for f in files], "different": []}
    missing, different = [], []
    for f in files:
        name = f.get("file") or f.get("name")
        if not name:
            continue
        try:
            p = safe_join(folder, name)
        except PermissionError:
            missing.append(name)
            continue
        if not p.is_file():
            missing.append(name)
            continue
        want = f.get("sha256")
        if want and sha256_file(p) != want:
            different.append(name)
    if missing or different:
        return {"detail": changed_detail(missing, different), "missing": missing, "different": different}
    return None


def changed_answer(check: dict, folder: str) -> JSON:
    """409 for a saved session whose raw files are missing or changed, with the two ways forward."""
    return problem(409, check["detail"], need="folder", folder=folder, missing=check.get("missing") or [],
                   different=check.get("different") or [], choices=["choose_folder", "new_session"],
                   new_session={"source": "folder", "path": folder} if folder and Path(folder).is_dir() else None)


# --------------------------------------------------------------------------------------------------------------
# Folder browser
# --------------------------------------------------------------------------------------------------------------
def roots() -> list[dict]:
    out = [{"name": "Home folder", "path": str(Path.home())}]
    if os.name == "nt":
        import string
        if hasattr(os, "listdrives"):
            drives = os.listdrives()
        else:
            drives = [d + ":\\" for d in string.ascii_uppercase if os.path.exists(d + ":\\")]
        out.extend({"name": f"Drive {p[:2]}", "path": p} for p in drives)
    else:
        if Path("/mnt").is_dir():
            with contextlib.suppress(OSError):
                for e in sorted(os.scandir("/mnt"), key=lambda e: e.name):
                    if len(e.name) == 1 and e.name.isalpha():
                        out.append({"name": f"Windows drive {e.name.upper()}:", "path": e.path})
        out.append({"name": "Computer", "path": "/"})
        for v in ("/Volumes", "/media"):
            if Path(v).is_dir():
                out.append({"name": v.strip("/"), "path": v})
    return out


_COUNTER = None
FS_SECONDS = 1.5           # time allowed for counting FCS files in the sub-folders of one listing


def _counter():
    global _COUNTER
    if _COUNTER is None:
        import concurrent.futures
        _COUNTER = concurrent.futures.ThreadPoolExecutor(max_workers=8, thread_name_prefix="fcs-count")
    return _COUNTER


def list_folder(path: str = "", seconds: float = FS_SECONDS) -> dict:
    """Sub-folders of a folder with the number of FCS files each holds (files themselves are not listed).

    Counting is limited in time, because folders on network or synchronised drives can be slow to list. A folder
    whose count is not finished in time has ``n_fcs`` null and ``counted`` false ("not counted").
    """
    import concurrent.futures
    t0 = time.monotonic()
    deadline = t0 + seconds
    p = Path(path).expanduser() if path else Path.home()
    try:
        # Resolving a mapped Windows drive jumps to the backing path and exposes its parent.
        p = Path(os.path.abspath(p)) if os.name == "nt" else p.resolve()
    except OSError:
        pass
    if not p.is_dir():
        return {"path": str(p), "exists": False, "parent": str(p.parent), "n_fcs": 0, "counted": True,
                "folders": [], "roots": roots()}
    folders = []
    try:
        with os.scandir(p) as it:
            for e in it:
                if time.monotonic() > t0 + max(5.0, 2 * seconds):     # listing the names themselves: generous
                    break
                if e.name.startswith((".", "$")) or e.name in ("node_modules", "__pycache__", "System Volume Information"):
                    continue
                try:
                    if e.is_dir():
                        folders.append({"name": e.name, "path": e.path})
                except OSError:
                    continue
                if len(folders) >= 400:
                    break
    except OSError:
        pass
    folders.sort(key=lambda f: f["name"].lower())
    pool = _counter()
    futures = {pool.submit(fcs_count, f["path"], 100000, deadline): f for f in folders}
    own = pool.submit(fcs_count, str(p), 100000, deadline)
    concurrent.futures.wait([own, *futures], timeout=max(0.05, deadline - time.monotonic() + 0.1))
    for fut, f in futures.items():
        n = fut.result() if fut.done() else None
        f["n_fcs"], f["counted"] = n, n is not None
    n_own = own.result() if own.done() else None
    return {"path": str(p), "exists": True, "parent": str(p.parent) if p.parent != p else None,
            "n_fcs": n_own, "counted": n_own is not None, "folders": folders, "roots": roots(),
            "seconds": round(time.monotonic() - t0, 3)}


# --------------------------------------------------------------------------------------------------------------
# Starting the server
# --------------------------------------------------------------------------------------------------------------
def bind(port: int = DEFAULT_PORT) -> socket.socket:
    """A listening socket on 127.0.0.1: the requested port, or a free one if it is taken."""
    for p in (port, 0):
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        if os.name != "nt":
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            sock.bind(("127.0.0.1", p))
            sock.listen(128)
            sock.set_inheritable(True)
            return sock
        except OSError:
            sock.close()
    raise OSError("No free port could be found on 127.0.0.1.")


def is_wsl() -> bool:
    if os.environ.get("WSL_DISTRO_NAME"):
        return True
    with contextlib.suppress(OSError):
        return "microsoft" in Path("/proc/version").read_text().lower()
    return False


def open_browser(url: str) -> bool:
    """Open ``url`` in the user's browser; under WSL in the Windows browser."""
    quiet = {"stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL, "stdin": subprocess.DEVNULL}
    if is_wsl():
        cwd = "/mnt/c" if Path("/mnt/c").is_dir() else None
        for cmd in (["wslview", url], ["cmd.exe", "/c", "start", "", url],
                    ["powershell.exe", "-NoProfile", "-Command", f"Start-Process '{url}'"]):
            if shutil.which(cmd[0]):
                try:
                    subprocess.Popen(cmd, cwd=cwd, **quiet)
                    return True
                except OSError:
                    continue
    if sys.platform == "darwin" and shutil.which("open"):
        with contextlib.suppress(OSError):
            subprocess.Popen(["open", url], **quiet)
            return True
    import webbrowser
    with contextlib.suppress(Exception):
        return webbrowser.open(url, new=2)
    return False


def serve(port: int = DEFAULT_PORT, *, open_in_browser: bool = True, sessions_dir: str | os.PathLike | None = None,
          token: str | None = None, quiet: bool = False) -> None:
    """Start the server and block until it is stopped with Ctrl+C."""
    import uvicorn
    os.environ.setdefault("LEGENDPLEX_ANALYZER_CONFIG", str(config_dir()))   # one settings folder for every part
    sock = bind(port)
    actual = sock.getsockname()[1]
    app = create_app(sessions_dir, token=token, port=actual)
    security: SecurityConfig = app.state.security

    def address() -> str:
        return f"http://127.0.0.1:{actual}/#code={security.new_code()}"

    url = address()
    if not quiet:
        print(f"\n{APP_NAME} is running at\n\n    {url}\n", flush=True)
        if actual != port:
            print(f"(Port {port} is in use, so port {actual} was chosen.)", flush=True)
        print(f"Sessions are saved in {app.state.sessions.root}.\n"
              "The address above works once; open it in your browser if no window opens by itself.\n"
              "Press Enter in this window for a new address (for another browser window), "
              "and Ctrl+C to stop the application.\n", flush=True)
    if sys.stdin is not None and sys.stdin.isatty():
        def new_addresses():
            for _ in sys.stdin:
                print(f"\nNew address (works once):\n\n    {address()}\n", flush=True)
        threading.Thread(target=new_addresses, name="new-address", daemon=True).start()
    config = uvicorn.Config(app, log_level="warning", access_log=False, http="h11", ws="none", lifespan="off",
                            server_header=False, date_header=False, timeout_keep_alive=5)
    server = uvicorn.Server(config)
    if open_in_browser:
        threading.Timer(0.6, open_browser, args=(url,)).start()
    try:
        server.run(sockets=[sock])
    except KeyboardInterrupt:
        pass
    finally:
        with contextlib.suppress(OSError):
            sock.close()
        if not quiet:
            print(f"{APP_NAME} has stopped.", flush=True)


def main(argv: list[str] | None = None, **overrides) -> int:
    """Command line of the server: ``python -m legendplex_analyzer.server.app [--port N] [--no-browser]``."""
    ap = argparse.ArgumentParser(prog="legendplex-analyzer serve", description=f"Start {APP_NAME} in the browser.")
    ap.add_argument("--port", type=int, default=DEFAULT_PORT, help="port on 127.0.0.1 (default 8765; a free port "
                                                                    "is chosen if it is taken)")
    ap.add_argument("--no-browser", action="store_true", help="do not open the browser")
    ap.add_argument("--sessions", default=None, help="folder in which sessions are saved")
    args = ap.parse_args(argv)
    port = int(overrides.get("port") or args.port)
    open_in_browser = overrides.get("open_browser", not args.no_browser)
    sessions = overrides.get("sessions_dir") or args.sessions
    serve(port, open_in_browser=bool(open_in_browser), sessions_dir=sessions)
    return 0


if __name__ == "__main__":
    sys.exit(main())
