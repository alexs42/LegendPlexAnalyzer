"""One decision per immutable outside request, including retries within a stream."""
from __future__ import annotations

import hashlib
import json
import re
import secrets
import threading
import time
from collections import OrderedDict

from .usage import OUTSIDE
from .providers import ProviderError


def fingerprint(*parts):
    return hashlib.sha256(json.dumps(parts, sort_keys=True, ensure_ascii=False, default=str).encode()).digest()


# Keep no request text here. Unused previews expire even if the page closes.
_previews = OrderedDict()
_lock = threading.Lock()
_waiting = {}


def issue(binding):
    token = secrets.token_urlsafe(32)
    with _lock:
        _previews[token] = (binding, time.monotonic() + 900)
        while len(_previews) > 128:
            _previews.popitem(last=False)
    return token


def consume(token, binding):
    if not isinstance(token, str):
        return False
    with _lock:
        expected, deadline = _previews.pop(token, (None, 0))
    return expected == binding and time.monotonic() <= deadline


def decide(token, send):
    """A later request is held by its own worker until this one-shot decision."""
    if not isinstance(token, str):
        return False
    with _lock:
        _previews.pop(token, None)  # Edit also invalidates an unused first preview.
        waiting = _waiting.pop(token, None)
        if waiting:
            event, accepted = waiting
            accepted.append(send is True)
            event.set()
        return bool(waiting)


def source_words(conv, args, session):
    """Conservatively include collisions, even a common word or a well number."""
    words = set()

    def collect(x):
        if isinstance(x, dict):
            for v in x.values():
                collect(v)
        elif isinstance(x, (tuple, list)):
            for v in x:
                collect(v)
        elif x is not None:
            words.update(re.findall(r"[^\W_]+", str(x).casefold()))

    collect([args.get("message"), args.get("question"), args.get("sample"),
             (args.get("view") or {}).get("draft"), args.get("corrections")])
    for file in (session.get("source") or {}).get("files") or []:
        # Voltages, timestamps, checksums and event counts are not names.
        if isinstance(file, dict):
            collect([file.get(k) for k in ("file", "filename", "name", "path", "label", "well_from_name")])
        else:
            collect(file)
    for ex in conv["exchanges"]:
        collect(ex.get("message"))
    for e in conv["pending"].values():
        collect(e["values"])
    return words


def marks(body, words):
    """Offsets in the exact body, in JS UTF-16 code units. Ignore encoded PNGs.

    Match the words in all dynamic text, including replies and file-derived
    facts. Static instructions and the output schema precede/follow the data.
    """
    if not words:
        return []
    start = body.find('"role": "user"')
    if start < 0:
        start = 0
    end = body.find('\n  "max_tokens":', start)
    end = len(body) if end < 0 else end
    result = []
    previous = offset = 0
    # A JSON newline immediately followed by a well is two characters
    # backslash+n, then the well. Do not swallow its first token as "nA3".
    tokens = (r'data:image/png;base64,[A-Za-z0-9+/=]+|iVBORw0KGgo[A-Za-z0-9+/=]{64,}|'
              r'\\(?:[nrtbf"\\/]|u[0-9a-fA-F]{4})|([^\W_]+)')
    for m in re.finditer(tokens, body[start:end]):
        if not m[1] or m[1].casefold() not in words:
            continue
        a, b = start + m.start(), start + m.end()
        offset += len(body[previous:a].encode("utf-16-le")) // 2
        previous = b
        stop = offset + len(m[0].encode("utf-16-le")) // 2
        result.append([offset, stop])
        offset = stop
    return result


def display(provider, document, words, token):
    return {"location": OUTSIDE, "destination": provider.destination(),
            "approval": {"token": token, "provider": provider.name, "destination": provider.destination()},
            "request": document, "marks": marks(document["body"], words)}


def gate(provider, emit, cancel, words, first=None):
    """Serialise prompts even for concurrent wells. A click wakes one sender."""
    serial = threading.Lock()

    def confirm(document):
        nonlocal first
        with serial:
            if cancel.cancelled:
                return False
            if first is not None:
                approved, first = first, None
                if document != approved:
                    raise ProviderError("The request changed. Review it again before sending.", "cancelled")
                return True
            token = secrets.token_urlsafe(32)
            event, accepted = threading.Event(), []
            with _lock:
                _waiting[token] = (event, accepted)
            cancel.on_cancel(event.set)
            try:
                emit("confirm", display(provider, document, words, token))
                event.wait(900)
                if not accepted or not accepted[0]:
                    cancel.cancel()
                    return False
                return not cancel.cancelled
            finally:
                with _lock:
                    _waiting.pop(token, None)

    return confirm
