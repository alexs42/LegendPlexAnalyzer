"""HTTP routes of the Assistant. The server mounts ``router`` under ``/api``.

Routes
    GET  /assistant/config                       settings without keys, state of every provider, tasks, last check
    PUT  /assistant/config                       change settings (an empty key field leaves the stored key)
    GET  /assistant/models?provider=             models of a provider (OpenRouter: live list, recommended first)
    GET, POST /sessions/{id}/assistant/documents     list readings or attach a design
    GET, DELETE /sessions/{id}/assistant/documents/{key}   inspect or remove the saved reading
    POST /sessions/{id}/assistant/ask            a message of the conversation or a quick task (events, see below)
    GET  /sessions/{id}/assistant/conversation   the conversation of the session: exchanges and the bundle
    POST /sessions/{id}/assistant/bundle/accept  accept current values, or keep/remove listed earlier values
    POST /assistant/confirm                      answer one in-stream preview or cancel an unused preview
    POST /assistant/models                       confirm a request for a remote model list
    POST /sessions/{id}/assistant/bundle/dismiss drop the bundle, or some of its entries
    POST /assistant/cancel                       stop a running task or check: {"run_id": ...}
    POST /assistant/check                        run the model check; progress as server-sent events
    GET  /assistant/check/results                stored results of earlier model checks

Request of ``ask`` (JSON)::

    {"task": "chat",                    # or a quick task: gates_well, gates_plate, curve, explain_item,
                                        #   summary, dilutions; quick tasks continue the same conversation
     "documents": ["<key>"],           # only for the documents task
     "message": "it is an IL-6 kit only",   # chat: what the operator typed, as typed
     "view": {"step": "plate" | "gates" | "signals" | "curves" | "results",
              "tab": "wells" | "channels" | "panel" | ...,  # the tab open in the step
              "well": "C4", "wells": ["C4", "C5"],          # the well in view and the selected wells
              "bead": "A4", "sample": "<key of a sample>",
              "draft": {                                    # what stands in a form but is not applied yet
                  "panel": {"name", "unit", "levels", "step", "beads": [{"id", "analyte", "top"}]},
                  "wells": {"wells": ["C3", ...], "values": {"type", "level", "name", "group", "matrix",
                                                            "dilution", "replicate", "set"}},
                  "channels": {"fsc", "ssc", "classification", "reporter", "time"},
                  "session": {"name", "operator"}}},
     "well": "C4", "bead": "A4", "item": "<id>",    # quick tasks, as before
     "shown_bundle": "B21-1", "shown_rev": 12,  # required to agree in words
     "corrections": {"F1": {"dilution": 8}},   # local edits of prepared fields
     "new_conversation": true,          # optional: forget the earlier exchanges of this session first
     "preview": true,                   # optional: answer with what would be sent (JSON), no model is called:
                                        #   {location, destination, sent: {system, text, images, history, bundle},
                                        #    question_as_sent, question_note, conversation, approval}; history are
                                        #   the earlier messages and bundle the waiting entries, exactly as sent
     "approval": "<token>"}             # required for a provider outside the own network (see preview)

Events of ``ask`` (text/event-stream), in this order:
    ``started`` {run_id}; ``status`` {text}; ``confirm`` {request, marks, approval} pauses a later outside request;
    ``sent`` {system, text, images, history, bundle, question_as_sent, question_note} for each request;
    ``delta`` {text}, any number: pieces of the answer text in order as the model writes them (names still coded
    when the provider is outside; the final text comes with ``answer``); ``progress`` {done, total, ...} (review of
    all wells); ``answer`` (the record below); ``error`` {message, kind}; ``done``.

The record of ``answer`` holds the usual fields (task, provider, model, location, thinking, prompt, seconds, usage,
valid) and ``answer``::

    {"text": "...",                     # names put back, references to facts filled in; sentences in which the
                                        #   model claims to have filled in or applied something are removed, and
                                        #   the text ends with bundle_line
     "bundle_line": "Prepared: panel with 4 analytes in pg/mL; standards in 16 wells; 80 sample wells.",
                                        # server summary from pending or applied edits. Bundle IDs are opaque.
     "marks": [...], "findings": [...],
     "proposals": [...],                # only proposals that can be applied (each with edits or preview_edits)
     "fill": [{"id": "F3",              # an entry prepared for a form; ids are unique within the session
               "form": "panel" | "wells" | "standards" | "labels" | "channels" | "session",
               "values": {...},          # the values for the form, as the form expects them; wells entries carry
                                         # "wells" (list) and the fields; "labels" entries carry "wells", "read"
                                         # ("16 standard, 80 sample") and "example" (one well as read)
               "origins": {"<field>": "you said" | "from the files" | "from the document" | "from the library" | "usual value" | "in the form"},
               "why": "...",
               "missing": ["top"],       # fields that only the operator can give (asked in questions)
               "check": "please check",  # only when the operator should read the values once more:
               "check_items": ["IL-4: 5,000 pg/mL", "IL-6: 2,500 pg/mL?", ...],  # concentrations of two or
                                         # more analytes in the conversation, numbers given without a unit
                                         # ("?"), several dilutions of one message; also listed in the text
               "notes": ["IL-1β: 10 ng/mL entered as 10,000 pg/mL"],  # conversions, also said in the text
               "against": {"panel:unit": "pg/mL", "bead:A4:top": null, "well:C3:dilution": 8,
                           "channel:reporter": "YL1-A", "meta:name": "..."},  # what each field held when the
                                         # entry was prepared
               "replaces": [{"field": "top", "bead": "A4" | "well": "C3" | "form": "panel", "old", "new"}],
               "edits": [...] | null}],  # the edits the bundle applies; null when the entry can only fill the form
     "questions": [{"text": "...", "options": ["A10", "B4"],     # at most two; options may be empty
                    "form": "panel" | "wells" | "standards" | "channels" | "session" | "",
                    "field": "id" | "top" | "unit" | "levels" | "step" | "name" | "analyte" (panel);
                             "dilution" | "sample" | "group" | "matrix" | "type" (wells); "preset" (standards);
                             "" when not known,
                    "analyte": "IL-6",          # only when the question is about one analyte
                    "wells": ["C3", ...]}],     # only when the question is about these wells
     "go_to": {"step": "plate", "tab": "panel", "well": null, "bead": null} | null,  # open this place
     "bundle": {"id": "B7",             # every entry still waiting (prepared now or earlier), complete, in order;
                "entries": [...],       #   null when nothing waits. Each value has a source message number.
                "earlier": [...], "keep_question": bool, "messages": {...},
                "conflicts": [...]} | null,   # A conflict is a field the operator changed after the
                                        #   entry was prepared: {entry, form, well, field, key, prepared_against,
                                        #   now, proposed} (field with bead, well or form as in replaces); it is
                                        #   never overwritten (show both values)
     "applied": {"bundle": "B6", "ids": ["F1", "F2"], "rev": 42, "skipped": [conflicts], "reason": "..."} | null,
                                        # Agreement accepts latest readings or answers a matching Keep question.
                                        #   Each batch has its own revision and Undo, logged with source "assistant".
                                        #   Reload the state at rev and offer Undo. Entries
                                        #   prepared in this answer are never applied in it.
     "conversation": {"id", "new": bool, "reason": "provider changed" | "asked" | null, "provider", "location",
                      "destination"}}   # a conversation held with one provider or address is never sent to
                                        #   another: a change starts a new conversation, and says so

Settings: every provider section has "thinking" (checks of gates and curves, default "low") and "chat_thinking"
(the conversation, default "off"); the settings page shows both.

Edits of entries: panel -> [{"type": "set_panel", "panel": {"name", "unit", "standards": {"levels", "step"},
"beads": [{"id", "size", "analyte", "top"}]}}] (the whole panel: beads the entry does not touch stay as they are;
an analyte without bead code is a bead without "id", kept as pending); wells, standards and labels ->
[{"type": "set_wells", "wells": {"C3": {...}}}] (labels: the importer's reading of the labels typed at the
cytometer, never the model's); channels -> [{"type": "set_channels", ...}]; session ->
[{"type": "set_meta", "name", "operator"}].

``POST /sessions/{id}/assistant/bundle/accept`` {"bundle": "B7", "corrections": {"F1": {"dilution": 8}}} -> {"applied": {...as above}, "bundle": {...} | null}.
When keep_question is true, send the new bundle id and a list of earlier value ids under keep or remove. 409
{"detail", "bundle"} when the bundle changed since it was shown (look again). ``POST .../bundle/dismiss``
{"bundle": "B7", "ids": ["F3"]?} -> {"bundle": {...} | null} (without ids: all). ``GET .../conversation`` ->
{"conversation": {...}, "exchanges": [{"message", "text", "fill", "questions", "go_to", "applied", "time"}],
"bundle": {...} | null} (last 20 exchanges).

Events of ``check``: ``started``, ``progress`` {done, total, arm, case, outcome}, ``result`` (the full result with
its summary), ``error``, ``done``.
"""
from __future__ import annotations

import asyncio
import json
import threading
import uuid
from typing import Callable

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse, StreamingResponse

from .usage import NETWORK, OUTSIDE
from . import check as model_check
from . import settings as S
from . import documents, review
from .providers import (LOCATION_WORDS, PROVIDERS, THINKING_LEVELS, CancelToken, Options, ProviderError,
                        all_status, make_provider)
from .redact import QUESTION_NOTE, question_note
from .tasks import TASKS, apply_bundle, bundle_id_of, bundle_of, dismiss, names_mode, options_from_settings, outgoing, prompt_version, run
from .tasks import conversation as _conversation
from .tasks import session_lock

router = APIRouter()
_RUNS: dict[str, CancelToken] = {}
_RUNS_LOCK = threading.Lock()


CHECKED_TASKS = ("gates_well", "gates_sheet", "curve")


def _last_check(s: dict) -> dict | None:
    """The newest model check of exactly the model, thinking level and prompt versions now chosen."""
    name = s.get("provider") or "openai_compatible"
    try:
        p = make_provider(name, s, S.config_dir())
        key = p.model_key(S.model_of(s, name))
    except ProviderError:
        return None
    versions = {t: prompt_version(t) for t in CHECKED_TASKS}
    return model_check.matching_result(S.config_dir(), name, key, S.thinking_of(s, name), versions)


def _config_payload(include_status: bool = True) -> dict:
    s = S.load()
    out = {"settings": S.public_view(s), "providers": [], "thinking_levels": list(THINKING_LEVELS),
           "tasks": {k: v["title"] for k, v in TASKS.items()},
           "prompt_versions": {k: prompt_version(k) for k in TASKS},
           "location_words": LOCATION_WORDS, "question_note": QUESTION_NOTE}
    if include_status:
        out["providers"] = all_status(s, S.config_dir())
        out["last_check"] = _last_check(s)
    chosen = s.get("provider") or "openai_compatible"
    loc = next((p.get("location") for p in out["providers"] if p.get("provider") == chosen), None)
    if loc not in LOCATION_WORDS:
        try:
            loc = make_provider(chosen, s, S.config_dir()).location()
        except ProviderError:
            loc = OUTSIDE
    out["location"] = loc if loc in LOCATION_WORDS else OUTSIDE
    try:
        out["question_note"] = question_note(names_mode(make_provider(chosen, s, S.config_dir()), s))
    except ProviderError:
        out["question_note"] = QUESTION_NOTE
    try:
        out["destination"] = make_provider(chosen, s, S.config_dir()).destination()
    except ProviderError:
        out["destination"] = ""
    out["location_words_now"] = LOCATION_WORDS[out["location"]]
    return out


@router.get("/assistant/config")
def get_config():
    return _config_payload()


@router.put("/assistant/config")
async def put_config(request: Request):
    try:
        update = await request.json()
    except (ValueError, json.JSONDecodeError):
        raise HTTPException(400, "The settings could not be read.") from None
    try:
        new = S.apply_update(S.load(), update if isinstance(update, dict) else {})
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None
    S.save(new)
    return _config_payload()


def _models_preview(p):
    document = p.models_document()
    binding = review.fingerprint(p.name, p.settings, document)
    return review.display(p, document, set(), review.issue(binding))


@router.post("/assistant/models")
async def confirm_models(request: Request):
    body = await _body(request)
    name = body.get("provider")
    if name not in ("openai_compatible", "openrouter"):
        raise HTTPException(400, "Choose a model server.")
    p = make_provider(name, S.load(), S.config_dir())
    if p.location() == NETWORK:
        raise HTTPException(409, "The model server changed.")
    p.confirm = lambda doc: review.consume(body.get("approval"), review.fingerprint(name, p.settings, doc))
    try:
        models = await asyncio.to_thread(p.models, refresh=True)
    except ProviderError as exc:
        raise HTTPException(409 if exc.kind == "cancelled" else 502, exc.message) from None
    return {"provider": name, "location": p.location(), "models": models}


@router.get("/assistant/models")
def get_models(provider: str = "", refresh: bool = False):
    s = S.load()
    name = provider or s.get("provider") or "openai_compatible"
    if name not in PROVIDERS:
        raise HTTPException(400, f"There is no provider called '{name}'.")
    try:
        p = make_provider(name, s, S.config_dir())
        if p.location() != NETWORK and hasattr(p, "models_document"):
            try:
                models = p.models()
            except ProviderError as exc:
                if exc.kind != "need_models":
                    raise
                models = []
            return {"provider": name, "location": p.location(), "location_words": LOCATION_WORDS[p.location()],
                    "models": models, "preview": _models_preview(p)}
        models = p.models(refresh=refresh)
    except ProviderError as exc:
        raise HTTPException(502, exc.message) from None
    loc = p.location()
    return {"provider": name, "location": loc, "location_words": LOCATION_WORDS[loc], "models": models}


def _sse(kind: str, data) -> str:
    return f"event: {kind}\ndata: {json.dumps(data, default=str)}\n\n"


def _stream(request: Request, work: Callable, final_event: str) -> StreamingResponse:
    """Run ``work(emit, cancel)`` in a worker thread and stream its events."""
    loop = asyncio.get_running_loop()
    queue: asyncio.Queue = asyncio.Queue()
    run_id = uuid.uuid4().hex[:12]
    token = CancelToken()
    with _RUNS_LOCK:
        _RUNS[run_id] = token

    def emit(kind, data):
        loop.call_soon_threadsafe(queue.put_nowait, (kind, data))

    def target():
        try:
            result = work(emit, token)
            emit(final_event, result)
        except ProviderError as exc:
            emit("error", exc.to_dict())
        except Exception as exc:  # noqa: BLE001 - any failure is reported to the operator in words
            emit("error", {"message": f"The Assistant stopped because of an unexpected error ({type(exc).__name__}).",
                           "kind": "server_error"})
        finally:
            loop.call_soon_threadsafe(queue.put_nowait, ("done", {}))

    threading.Thread(target=target, daemon=True).start()

    async def events():
        completed = False
        try:
            yield _sse("started", {"run_id": run_id})
            while True:
                try:
                    kind, data = await asyncio.wait_for(queue.get(), timeout=10.0)
                except asyncio.TimeoutError:
                    if await request.is_disconnected():
                        token.cancel()
                    yield ": waiting\n\n"
                    continue
                yield _sse(kind, data)
                if kind == "done":
                    completed = True
                    break
        finally:
            if not completed:
                token.cancel()
            with _RUNS_LOCK:
                _RUNS.pop(run_id, None)

    return StreamingResponse(events(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


def _effects(handle, result: dict) -> None:
    """Add to every proposal that can be applied the change of results it would cause."""
    answer = result.get("answer") or {}
    for p in answer.get("proposals") or []:
        edits = p.get("edits") or p.get("preview_edits")
        if not p.get("valid") or not edits:
            continue
        try:
            preview = handle.preview(edits if p.get("edits") else edits[:1])
            changes = preview.get("changes") or []
            p["changes"] = changes[:40]
            p["n_changes"] = len(changes)
        except Exception:  # noqa: BLE001 - a preview that fails leaves the proposal without its effect
            p["changes"] = None
            p["effect_note"] = "The effect of this proposal could not be computed."


@router.get("/sessions/{session_id}/assistant/documents")
def documents_list(session_id: str, request: Request):
    handle = _session_of(request, session_id)
    with handle.lock:
        return {"documents": documents.listing(handle)}


@router.post("/sessions/{session_id}/assistant/documents")
async def documents_upload(session_id: str, request: Request, report: bool = False):
    handle = _session_of(request, session_id)
    try:
        async with request.form(max_files=1, max_fields=0) as form:
            upload = form.get("file")
            if not getattr(upload, "filename", None):
                raise HTTPException(400, "Choose one design file.")
            data = await upload.read(documents.MAX_BYTES + 1)
            doc = await asyncio.to_thread(documents.extract, upload.filename, data)
        return {"documents": await asyncio.to_thread(documents.attach, handle, doc)}
    except documents.DocumentError as exc:
        # The attachment tray requests a reading report. A file the reader
        # declines is an expected outcome, unlike a malformed request.
        if report:
            return {"rejected": str(exc)}
        raise HTTPException(400, str(exc)) from None


@router.get("/sessions/{session_id}/assistant/documents/{key}")
@router.delete("/sessions/{session_id}/assistant/documents/{key}")
def document(session_id: str, key: str, request: Request):
    handle = _session_of(request, session_id)
    try:
        with handle.lock:
            if request.method == "DELETE":
                return {"documents": documents.remove(handle, key)}
            return documents.get(handle, key)
    except (documents.DocumentError, FileNotFoundError):
        raise HTTPException(404, "This document is no longer attached. Refresh the list.") from None


@router.post("/sessions/{session_id}/assistant/ask")
async def ask(session_id: str, request: Request):
    handle = request.app.state.sessions.get(session_id)
    if handle is None:
        raise HTTPException(404, "There is no session with this identifier.")
    try:
        body = await request.json()
    except (ValueError, json.JSONDecodeError):
        raise HTTPException(400, "The request could not be read.") from None
    task = (body or {}).get("task") or ""
    if task not in TASKS:
        raise HTTPException(400, f"There is no task called '{task}'.")
    s = S.load()
    selected = []
    if task == "documents":
        try:
            selected = await asyncio.to_thread(documents.selected, handle, body.get("documents"))
        except (documents.DocumentError, FileNotFoundError) as exc:
            raise HTTPException(400, str(exc) if isinstance(exc, documents.DocumentError) else
                                "A document was removed. Refresh the list.") from None
    direct = bool(selected) and all(d["direct"] for d in selected)
    if not s.get("enabled") and not direct:
        raise HTTPException(409, "The Assistant is switched off. Switch it on in the settings.")
    provider = make_provider(s.get("provider") or "openai_compatible", s, S.config_dir())
    args = {k: body.get(k) for k in ("well", "bead", "sample", "item", "question", "view", "message",
                                     "new_conversation", "answering", "shown_question", "shown_bundle", "shown_rev",
                                     "corrections") if body.get(k) is not None}
    if selected:
        args["_documents"] = selected
        if direct and body.get("preview"):
            return {"location": NETWORK, "local_only": True}
    location = provider.location()

    outside = location != NETWORK and not direct
    if outside or body.get("preview"):
        options = None
        if outside:
            options = options_from_settings(s, provider.name)
            if task in ("chat", "documents"):
                options.thinking = S.thinking_of(s, provider.name, chat=True)
        try:
            out = await asyncio.to_thread(outgoing, handle, task, args, names=names_mode(provider, s),
                                          provider=provider, options=options)
        except ProviderError as exc:
            if outside and exc.kind == "need_models":
                preview = _models_preview(provider)
                if body.get("preview"):
                    return preview
                return JSONResponse(status_code=409, content={"reason": "approval_required", "preview": preview,
                                                              "detail": exc.message})
            raise HTTPException(400, exc.message) from None
        document = out.pop("document", None)
        words = out.pop("words", None)
        payload = {"location": location, "location_words": LOCATION_WORDS[location],
                   "destination": provider.destination(), "conversation": out.pop("conversation"),
                   "sent": out, "question_as_sent": out["question_as_sent"],
                   "question_note": out["question_note"], "approval": None}
        if not outside:
            return payload
        binding = review.fingerprint(session_id, provider.name, provider.destination(), task, args, document,
                                     s.get(provider.name), (handle.state() or {}).get("rev"))
        if body.get("preview") or not review.consume(body.get("approval"), binding):
            payload.update(review.display(provider, document, words, review.issue(binding)))
            if body.get("preview"):
                return payload
            reason = "approval_changed" if body.get("approval") else "approval_required"
            return JSONResponse(status_code=409, content={"reason": reason, "preview": payload,
                                "detail": "Review this request before sending it outside your network."})
    elif body.get("approval"):
        raise HTTPException(409, "The destination changed. Review your message again.")

    def work(emit, cancel):
        if outside:
            provider.confirm = review.gate(provider, emit, cancel, words, document)
        result = run(handle, task, args, provider, s, emit=emit, cancel=cancel)
        _effects(handle, result)
        return result

    return _stream(request, work, "answer")


def _session_of(request: Request, session_id: str):
    handle = request.app.state.sessions.get(session_id)
    if handle is None:
        raise HTTPException(404, "There is no session with this identifier.")
    return handle


def _session_state(handle) -> dict:
    try:
        return (handle.state() or {}).get("session") or {}
    except Exception:  # noqa: BLE001 - a session that is not ready has no state yet
        return {}


async def _body(request: Request) -> dict:
    try:
        body = await request.json()
    except (ValueError, json.JSONDecodeError):
        body = {}
    return body if isinstance(body, dict) else {}


@router.get("/sessions/{session_id}/assistant/conversation")
def get_conversation(session_id: str, request: Request):
    handle = _session_of(request, session_id)
    with session_lock(handle):
        conv = _conversation(session_id)
        exchanges = [{k: ex.get(k) for k in ("task", "turn", "message", "text", "fill", "questions", "go_to",
                                              "applied", "time")} for ex in conv["exchanges"][-20:]]
        for ex in exchanges:
            if ex is not exchanges[-1] or ex["turn"] != conv.get("turn"):
                ex["questions"] = []
        return {"conversation": {"id": conv.get("id"), "where": conv.get("where")},
                "exchanges": exchanges, "bundle": bundle_of(conv, _session_state(handle), handle=handle)}


@router.post("/sessions/{session_id}/assistant/conversation/reset")
def reset_conversation(session_id: str, request: Request):
    handle = _session_of(request, session_id)
    with session_lock(handle):
        _conversation(session_id, reset=True)
        return get_conversation(session_id, request)


@router.post("/sessions/{session_id}/assistant/bundle/preview")
async def preview_bundle(session_id: str, request: Request):
    """Recompute the full change list for local corrections without modifying the conversation."""
    handle = _session_of(request, session_id)
    body = await _body(request)
    with session_lock(handle):
        conv = _conversation(session_id)
        if not body.get("bundle") or body.get("bundle") != bundle_id_of(conv):
            return JSONResponse(status_code=409, content={"detail": "The prepared entries changed.",
                                "bundle": bundle_of(conv, _session_state(handle), handle=handle)})
        try:
            if body.get("corrections"):
                conv.pop("keep_question", None)
            return {"bundle": bundle_of(conv, _session_state(handle), body.get("corrections"), handle=handle)}
        except (ValueError, KeyError, TypeError, AttributeError) as exc:
            return JSONResponse(status_code=422, content={"detail": str(exc)})


@router.post("/sessions/{session_id}/assistant/bundle/accept")
async def accept_bundle(session_id: str, request: Request):
    """Apply just this decision as one edit batch with its own Undo."""
    handle = _session_of(request, session_id)
    body = await _body(request)
    conv = _conversation(session_id)
    current = bundle_of(conv, _session_state(handle), handle=handle)
    if current is None or body.get("bundle") != current["id"]:
        return JSONResponse(status_code=409, content={
            "detail": "The prepared entries changed since they were shown; look at them again.", "bundle": current})
    try:
        applied = await asyncio.to_thread(apply_bundle, handle, conv, current["id"],
                                          corrections=body.get("corrections"), keep=body.get("keep"),
                                          remove=body.get("remove"))
    except Exception as exc:  # noqa: BLE001 - the engine refused the batch; nothing changed
        return JSONResponse(status_code=409, content={"detail": f"The prepared entries were not applied. {exc}",
                                                       "bundle": bundle_of(_conversation(session_id), _session_state(handle), handle=handle)})
    return {"applied": applied, "bundle": bundle_of(conv, _session_state(handle), handle=handle)}


@router.post("/sessions/{session_id}/assistant/bundle/dismiss")
async def dismiss_bundle(session_id: str, request: Request):
    handle = _session_of(request, session_id)
    body = await _body(request)
    with session_lock(handle):
        conv = _conversation(session_id)
        current = bundle_of(conv, _session_state(handle), handle=handle)
        if body.get("bundle") and (not current or body["bundle"] != current["id"]):
            return JSONResponse(status_code=409, content={"detail": "The prepared entries changed.", "bundle": current})
        dismiss(conv, [str(i) for i in body.get("ids") or []] or None)
        return {"bundle": bundle_of(conv, _session_state(handle), handle=handle)}


@router.post("/assistant/confirm")
async def confirm_request(request: Request):
    body = await _body(request)
    accepted = review.decide(body.get("token"), body.get("send"))
    if body.get("send") and not accepted:
        raise HTTPException(409, "That request is no longer waiting for confirmation.")
    return {"confirmed": accepted and body.get("send") is True}


@router.post("/assistant/cancel")
async def cancel(request: Request):
    try:
        body = await request.json()
    except (ValueError, json.JSONDecodeError):
        body = {}
    run_id = (body or {}).get("run_id")
    with _RUNS_LOCK:
        token = _RUNS.get(run_id)
    if token is None:
        return {"cancelled": False, "message": "No running task has this identifier."}
    token.cancel()
    return {"cancelled": True}


@router.post("/assistant/check")
async def run_model_check(request: Request):
    try:
        body = await request.json()
    except (ValueError, json.JSONDecodeError):
        body = {}
    body = body or {}
    s = S.load()
    name = body.get("provider") or s.get("provider") or "openai_compatible"
    if name not in PROVIDERS:
        raise HTTPException(400, f"There is no provider called '{name}'.")
    provider = make_provider(name, s, S.config_dir())
    thinking = body.get("thinking") or S.thinking_of(s, name)
    if thinking not in THINKING_LEVELS:
        raise HTTPException(400, "The thinking level must be off, low, high or max.")
    model = body.get("model") or (s.get(name) or {}).get("model") or "auto"
    arms = tuple(a for a in (body.get("arms") or model_check.ARMS) if a in model_check.ARMS) or model_check.ARMS
    seed = body.get("seed") if body.get("set") == "fresh" else None
    if body.get("set") == "fresh" and seed is None:
        seed = int(uuid.uuid4().int % 100000)
    repeat = max(1, min(int(body.get("repeat") or 1), 5))
    limits = s.get("limits") or {}

    def work(emit, cancel_token):
        if provider.location() != NETWORK:
            provider.confirm = review.gate(provider, emit, cancel_token, set())
            if hasattr(provider, "models_document") and model == "auto":
                try:
                    provider.resolve_model(model)
                except ProviderError as exc:
                    if exc.kind != "need_models":
                        raise
                    provider.models(refresh=True)
        options = Options(model=model, thinking=thinking, timeout=float(limits.get("seconds_per_request") or 300),
                          cancel=cancel_token)
        return model_check.run_check(provider, options, arms=arms, seed=seed, repeat=repeat, emit=emit,
                                     store=S.config_dir())

    return _stream(request, work, "result")


@router.get("/assistant/check/results")
def check_results():
    return {"results": model_check.stored_results(S.config_dir())}
