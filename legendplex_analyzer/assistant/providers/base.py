"""Shared parts of the language-model providers.

Every provider offers one call, ``complete(messages, images, schema, options)``, which sends a conversation
with rendered plots to a model and returns a ``Reply``. A provider never decides anything about the data: it
only transports text and images and returns the model's answer, parsed and checked against the answer schema.

Messages are dictionaries ``{"role": "system" | "user" | "assistant", "content": ...}``. The content is either
a string or a list of parts, ``{"type": "text", "text": ...}`` and ``{"type": "image", "png": bytes,
"name": ...}``. Images given in the ``images`` argument are attached to the last user message.
"""
from __future__ import annotations

import base64
import json
import os
import re
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Callable

from ..usage import OUTSIDE

THINKING_LEVELS = ("off", "low", "high", "max")

# Variables that would make a command-line program bill a metered account instead of the user's subscription.
METERED_KEY_VARIABLES = ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "OPENAI_API_KEY", "CODEX_API_KEY",
                         "OPENROUTER_API_KEY")


class ProviderError(Exception):
    """A failure explained in plain language. ``kind`` lets the interface choose what to offer next."""

    KINDS = ("not_installed", "not_signed_in", "no_key", "unreachable", "timeout", "cancelled", "refused",
             "invalid_answer", "server_error", "bad_request", "need_models")

    def __init__(self, message: str, kind: str = "server_error", detail: str = ""):
        super().__init__(message)
        self.message = message
        self.kind = kind
        self.detail = detail[:2000]

    def to_dict(self) -> dict:
        return {"message": self.message, "kind": self.kind}


class CancelToken:
    """Set by the caller to stop a running request; providers check it while they wait."""

    def __init__(self):
        self._event = threading.Event()
        self._hooks: list[Callable[[], None]] = []
        self._lock = threading.Lock()

    def cancel(self) -> None:
        self._event.set()
        with self._lock:
            hooks = list(self._hooks)
        for hook in hooks:
            try:
                hook()
            except Exception:  # noqa: BLE001 - a failing hook must not hide the cancellation
                pass

    @property
    def cancelled(self) -> bool:
        return self._event.is_set()

    def on_cancel(self, hook: Callable[[], None]) -> None:
        with self._lock:
            self._hooks.append(hook)
        if self.cancelled:
            hook()

    def wait(self, seconds: float) -> bool:
        return self._event.wait(seconds)


@dataclass
class Options:
    model: str = "auto"
    thinking: str = "off"              # off, low, high, max
    timeout: float = 300.0             # seconds for one request
    max_tokens: int | None = None      # None: chosen from the thinking level
    temperature: float = 0.0
    cancel: CancelToken | None = None
    extra: dict = field(default_factory=dict)
    on_delta: Callable[[str], None] | None = None   # called with the answer text received so far, when streamed
    on_request: Callable[[str], None] | None = None  # destination of each model request handed to the transport

    def output_budget(self) -> int:
        if self.max_tokens:
            return int(self.max_tokens)
        return {"off": 6000, "low": 16000, "high": 32000, "max": 64000}.get(self.thinking, 8192)


@dataclass
class Reply:
    json: dict | None                  # the parsed answer, or None when it could not be read
    text: str                          # the raw text of the answer
    usage: dict                        # tokens and, where the provider reports it, cost in US dollars
    seconds: float
    model: str                         # the model that answered, as the provider names it
    thinking: str = "off"              # the thinking level that was actually used
    notes: list[str] = field(default_factory=list)    # adjustments made on the way, in plain words
    problems: list[str] = field(default_factory=list)  # why the answer does not match the schema, if it does not

    def to_dict(self) -> dict:
        return {"json": self.json, "text": self.text, "usage": self.usage, "seconds": round(self.seconds, 2),
                "model": self.model, "thinking": self.thinking, "notes": self.notes, "problems": self.problems}


# --------------------------------------------------------------------------------------------------------------
# Messages
# --------------------------------------------------------------------------------------------------------------
def normalise_messages(messages: list[dict], images: list | None = None) -> list[dict]:
    """Return messages whose content is always a list of parts, with ``images`` attached to the last user turn."""
    out = []
    for m in messages:
        content = m.get("content", "")
        parts = [{"type": "text", "text": content}] if isinstance(content, str) else [dict(p) for p in content]
        out.append({"role": m.get("role", "user"), "content": parts})
    if images:
        target = next((m for m in reversed(out) if m["role"] == "user"), None)
        if target is None:
            target = {"role": "user", "content": []}
            out.append(target)
        for i, img in enumerate(images):
            target["content"].append(image_part(img, i))
    return out


def image_part(img: Any, index: int = 0) -> dict:
    if isinstance(img, (bytes, bytearray)):
        return {"type": "image", "png": bytes(img), "name": f"figure_{index + 1}.png"}
    if isinstance(img, dict) and "png" in img:
        return {"type": "image", "png": bytes(img["png"]), "name": img.get("name") or f"figure_{index + 1}.png"}
    raise ProviderError("An image for the model was not a PNG picture.", "bad_request")


def data_url(png: bytes) -> str:
    return "data:image/png;base64," + base64.b64encode(png).decode("ascii")


def system_text(messages: list[dict]) -> str:
    return "\n\n".join(p["text"] for m in messages if m["role"] == "system" for p in m["content"]
                       if p["type"] == "text")


def transcript(messages: list[dict]) -> tuple[str, list[dict]]:
    """Flatten a conversation into one prompt for programs that accept a single message.

    Returns the text and the image parts in order of appearance. Earlier model answers are quoted so that the
    model sees what it asked for in a previous round.
    """
    chunks, images = [], []
    turns = [m for m in messages if m["role"] != "system"]
    for m in turns:
        texts = []
        for p in m["content"]:
            if p["type"] == "text":
                texts.append(p["text"])
            elif p["type"] == "image":
                images.append(p)
                texts.append(f"[Attached image {len(images)}: {p.get('name', '')}]")
        body = "\n".join(texts)
        if len(turns) > 1:
            label = "Your earlier answer" if m["role"] == "assistant" else "Message"
            chunks.append(f"--- {label} ---\n{body}")
        else:
            chunks.append(body)
    return "\n\n".join(chunks), images


# --------------------------------------------------------------------------------------------------------------
# Reading and checking the answer
# --------------------------------------------------------------------------------------------------------------
_THINK = re.compile(r"<think>.*?</think>", re.S | re.I)
_FENCE = re.compile(r"```(?:json)?\s*(.*?)```", re.S | re.I)


def extract_json(text: str) -> Any:
    """Find the JSON object in a model's text: as a whole, inside a code fence, or as the first balanced object."""
    if text is None:
        raise ValueError("The model returned no text.")
    t = _THINK.sub("", text).strip()
    if not t:
        raise ValueError("The model returned an empty answer.")
    try:
        return json.loads(t)
    except json.JSONDecodeError:
        pass
    for m in _FENCE.finditer(t):
        try:
            return json.loads(m.group(1).strip())
        except json.JSONDecodeError:
            continue
    start = t.find("{")
    while start >= 0:
        depth, in_str, esc = 0, False, False
        for i in range(start, len(t)):
            ch = t[i]
            if in_str:
                if esc:
                    esc = False
                elif ch == "\\":
                    esc = True
                elif ch == '"':
                    in_str = False
            elif ch == '"':
                in_str = True
            elif ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    try:
                        return json.loads(t[start:i + 1])
                    except json.JSONDecodeError:
                        break
        start = t.find("{", start + 1)
    raise ValueError("The answer did not contain a readable JSON object.")


def validate(value: Any, schema: dict, path: str = "answer") -> list[str]:
    """Check a value against the subset of JSON Schema used for answers. Returns problems in plain words."""
    problems: list[str] = []
    types = schema.get("type")
    if types is not None:
        allowed = types if isinstance(types, list) else [types]
        if not any(_is_type(value, t) for t in allowed):
            return [f"{path} should be {' or '.join(allowed)}, not {type(value).__name__}."]
    if "enum" in schema and value not in schema["enum"]:
        problems.append(f"{path} is {value!r}, which is not one of {schema['enum']}.")
    if isinstance(value, dict):
        props = schema.get("properties", {})
        for key in schema.get("required", []):
            if key not in value:
                problems.append(f"{path} lacks the field '{key}'.")
        for key, sub in value.items():
            if key in props:
                problems.extend(validate(sub, props[key], f"{path}.{key}"))
            elif schema.get("additionalProperties") is False:
                problems.append(f"{path} has an unexpected field '{key}'.")
    if isinstance(value, list) and "items" in schema:
        for i, item in enumerate(value):
            problems.extend(validate(item, schema["items"], f"{path}[{i}]"))
    return problems


def _is_type(value: Any, t: str) -> bool:
    return {
        "object": isinstance(value, dict),
        "array": isinstance(value, list),
        "string": isinstance(value, str),
        "number": isinstance(value, (int, float)) and not isinstance(value, bool),
        "integer": isinstance(value, int) and not isinstance(value, bool),
        "boolean": isinstance(value, bool),
        "null": value is None,
    }.get(t, True)


def read_answer(text: str, schema: dict | None) -> tuple[dict | None, list[str]]:
    """Parse and check the text of an answer. Without a schema the text is returned as ``{"answer": text}``."""
    if schema is None:
        return {"answer": _THINK.sub("", text or "").strip()}, []
    try:
        value = extract_json(text)
    except ValueError as exc:
        return None, [str(exc)]
    problems = validate(value, schema)
    return (value if isinstance(value, dict) else None), problems


# --------------------------------------------------------------------------------------------------------------
# Waiting with cancellation
# --------------------------------------------------------------------------------------------------------------
def run_cancellable(fn: Callable[[], Any], options: Options, on_abandon: Callable[[], None] | None = None) -> Any:
    """Run ``fn`` in a worker thread and wait for it, giving up when the token is cancelled or time runs out."""
    box: dict = {}

    def work():
        try:
            box["value"] = fn()
        except BaseException as exc:  # noqa: BLE001 - re-raised in the caller's thread
            box["error"] = exc

    worker = threading.Thread(target=work, daemon=True)
    worker.start()
    deadline = time.monotonic() + options.timeout + 5.0
    token = options.cancel
    while worker.is_alive():
        if token is not None and token.cancelled:
            if on_abandon:
                on_abandon()
            raise ProviderError("The request was cancelled.", "cancelled")
        if time.monotonic() > deadline:
            if on_abandon:
                on_abandon()
            raise ProviderError(f"The model did not answer within {options.timeout:.0f} seconds.", "timeout")
        worker.join(0.1)
    if "error" in box:
        raise box["error"]
    return box.get("value")


# Variables a command-line program may inherit: the search path, the home and settings folders, language and
# terminal, time zone, temporary folders, proxies and certificates, and the Windows system folders. Nothing else is
# passed on, so that no access key or sign-in token of another service reaches the child process.
ALLOWED_ENVIRONMENT = (
    "PATH", "HOME", "USER", "LOGNAME", "SHELL", "LANG", "LANGUAGE", "TERM", "COLORTERM", "TZ", "TMPDIR", "TEMP", "TMP",
    "http_proxy", "https_proxy", "no_proxy", "all_proxy", "HTTP_PROXY", "HTTPS_PROXY", "NO_PROXY", "ALL_PROXY",
    "SSL_CERT_FILE", "SSL_CERT_DIR", "REQUESTS_CA_BUNDLE", "CURL_CA_BUNDLE", "NODE_EXTRA_CA_CERTS",
    "XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_CACHE_HOME", "XDG_STATE_HOME", "XDG_RUNTIME_DIR",
    "CODEX_HOME", "CLAUDE_CONFIG_DIR",
    "SYSTEMROOT", "SystemRoot", "WINDIR", "COMSPEC", "PATHEXT", "USERPROFILE", "APPDATA", "LOCALAPPDATA",
    "PROGRAMDATA", "ProgramFiles", "ProgramFiles(x86)", "HOMEDRIVE", "HOMEPATH", "NUMBER_OF_PROCESSORS",
)


def clean_environment(extra_remove: tuple[str, ...] = ()) -> dict:
    """The environment for a command-line program: only the variables of the allow-list (and LC_* settings)."""
    env = {k: v for k, v in os.environ.items() if k in ALLOWED_ENVIRONMENT or k.startswith("LC_")}
    for name in METERED_KEY_VARIABLES + tuple(extra_remove):
        env.pop(name, None)
    return env


def short_error(text: str, limit: int = 300) -> str:
    text = re.sub(r"\s+", " ", str(text or "")).strip()
    return text[:limit] + ("..." if len(text) > limit else "")


def scrub(value, secrets: list[str]):
    """Remove access keys from a reply (text or nested JSON) before it is stored or shown."""
    secrets = [s for s in secrets if s and len(s) >= 4]
    if not secrets:
        return value
    if isinstance(value, str):
        return redact_secrets(value, secrets)
    if isinstance(value, list):
        return [scrub(v, secrets) for v in value]
    if isinstance(value, dict):
        return {k: scrub(v, secrets) for k, v in value.items()}
    return value


def redact_secrets(text: str, secrets: list[str]) -> str:
    for s in secrets:
        if s and len(s) >= 4:
            text = text.replace(s, "[key withheld]")
    return re.sub(r"(sk-[A-Za-z0-9_\-]{6})[A-Za-z0-9_\-]{10,}", r"\1[withheld]", text)


class Provider:
    """Interface of a provider. Subclasses implement ``status``, ``models`` and ``_complete``."""

    name = "base"
    label = "Provider"

    def __init__(self, settings: dict | None = None):
        self.settings = dict(settings or {})
        # Per running task, supplied only by the local confirmation UI.
        self.confirm: Callable[[dict], bool] | None = None

    def request_document(self, messages, schema, options):
        """The application input for a provider with no further formatting."""
        text, images = transcript(messages)
        return {"body": text, "system": system_text(messages), "schema": json.dumps(schema),
                "images": [data_url(im["png"]) for im in images]}

    def require_confirmation(self, document, options):
        if not self.confirm or not self.confirm(document) or (options.cancel and options.cancel.cancelled):
            raise ProviderError("The request was not sent.", "cancelled")

    def location(self) -> str:
        return OUTSIDE

    def parallel(self) -> int:
        return int(self.settings.get("parallel") or 2)

    def status(self) -> dict:
        raise NotImplementedError

    def models(self, refresh: bool = False) -> list[dict]:
        return []

    def destination(self) -> str:
        """Who receives what is sent: the origin of a server, or the service behind a command-line program."""
        return self.name

    def model_key(self, model: str | None = None) -> str:
        """A stable name of the model that will answer, used to match a stored model check to the settings."""
        return f"{self.name}:{model or self.settings.get('model') or 'default'}"

    def thinking_levels(self, model: str | None = None) -> dict:
        """Map each thinking level of the interface to what this provider will actually use."""
        return {level: level for level in THINKING_LEVELS}

    def complete(self, messages: list[dict], images: list | None = None, schema: dict | None = None,
                 options: Options | None = None) -> Reply:
        options = options or Options()
        if options.thinking not in THINKING_LEVELS:
            raise ProviderError(f"The thinking level '{options.thinking}' is not one of off, low, high, max.",
                                "bad_request")
        if options.cancel is not None and options.cancel.cancelled:
            raise ProviderError("The request was cancelled.", "cancelled")
        msgs = normalise_messages(messages, images)
        return self._complete(msgs, schema, options)

    def _complete(self, messages: list[dict], schema: dict | None, options: Options) -> Reply:
        raise NotImplementedError
