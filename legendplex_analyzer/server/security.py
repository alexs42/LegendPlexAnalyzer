"""Protection of the local server against other web pages and other programs.

The server listens on 127.0.0.1 only, so no other computer can reach it. A web page that is open in the same
browser could still try to send requests to it, and so could another program on the same computer. Five
measures prevent that.

1. Access token, no cookie. A random token is created at every launch and is never part of an address. The
   address printed in the terminal carries a one-use code instead, after ``#code=`` (a fragment, which the
   browser never sends to a server). The page exchanges the code once with ``POST /api/access`` for the token,
   keeps the token in its memory and in ``sessionStorage`` (so that a reload works), and sends it in the header
   ``X-LPA-Token`` with every request below ``/api``, images, downloads and streams included. A used or unknown
   code is refused. A new code is printed only in the terminal where the server runs (press Enter there).
2. Host check. A request whose ``Host`` header is not exactly ``127.0.0.1``, ``localhost`` or ``[::1]`` with the
   server's port is refused. This defeats DNS rebinding, in which a hostile web site makes its own host name
   point at 127.0.0.1.
3. Origin check. A request that carries an ``Origin`` header must name exactly this server (scheme ``http``,
   one of the hosts above, the server's port); any other origin is refused. The server never sends CORS
   headers, so a browser never lets another origin read a response.
4. Size limits. Request bodies are limited (uploads of raw files to 4 GiB in total and 1 GiB per file, every
   other request to 16 MiB), and a body that exceeds its limit is cut off with status 413.
5. Security headers. Every response carries a content security policy that allows only the application's own
   files (no external scripts, styles, fonts, images or connections), and headers that forbid framing, MIME
   sniffing and referrers. Exported files carry a stricter policy because they are complete documents.

Uploaded file names are reduced to a plain file name (``safe_filename``) and every path the server writes is
checked to stay inside the folder chosen for it (``safe_join``).
"""
from __future__ import annotations

import json
import os
import re
import secrets
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable

TOKEN_HEADER = "x-lpa-token"
TOKEN_QUERY = "token"

MiB = 1024 * 1024
GiB = 1024 * MiB

#: Content security policy of the application pages: only the application's own files. Inline style
#: attributes are allowed because the interface positions plot elements with them; inline scripts are not.
APP_CSP = (
    "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; "
    "font-src 'self'; connect-src 'self'; worker-src 'self' blob:; object-src 'none'; base-uri 'none'; "
    "frame-ancestors 'none'; form-action 'self'"
)
#: Policy of exported documents (report, figures): nothing outside the document itself.
DOCUMENT_CSP = (
    "default-src 'none'; img-src data:; style-src 'unsafe-inline'; font-src data:; base-uri 'none'; "
    "form-action 'none'; frame-ancestors 'none'"
)

COMMON_HEADERS = {
    "x-content-type-options": "nosniff",
    "referrer-policy": "no-referrer",
    "x-frame-options": "DENY",
    "cross-origin-opener-policy": "same-origin",
    "cross-origin-resource-policy": "same-origin",
    "permissions-policy": "camera=(), microphone=(), geolocation=(), usb=(), payment=(), interest-cohort=()",
}

LOOPBACK_NAMES = {"127.0.0.1", "localhost", "::1", "[::1]"}


@dataclass
class Limits:
    """Largest accepted request bodies, in bytes."""

    upload_total: int = 4 * GiB
    upload_file: int = 1 * GiB
    upload_files: int = 5000
    body: int = 16 * MiB


@dataclass
class SecurityConfig:
    """Settings of one launch of the server: the token, the one-use codes, the port and the limits."""

    token: str = field(default_factory=lambda: secrets.token_urlsafe(32))
    port: int | None = None
    limits: Limits = field(default_factory=Limits)
    upload_paths: tuple[str, ...] = ("/api/sessions/upload", "/api/plate/layout", "/api/panels/import")
    open_paths: tuple[str, ...] = ("/api/access",)
    codes: set = field(default_factory=set)

    def new_code(self) -> str:
        """A one-use code for the address printed in the terminal."""
        code = secrets.token_urlsafe(18)
        self.codes.add(code)
        return code

    def use_code(self, code: str | None) -> bool:
        """True, and the code is spent, if ``code`` is a code that has not been used yet."""
        if not code:
            return False
        for c in list(self.codes):
            if secrets.compare_digest(str(code), c):
                self.codes.discard(c)
                return True
        return False

    def check_token(self, value: str | None) -> bool:
        return bool(value) and secrets.compare_digest(str(value), self.token)

    def host_allowed(self, host_header: str | None) -> bool:
        """True if the Host header is exactly 127.0.0.1, localhost or [::1] with this server's port."""
        if not host_header:
            return False
        value = host_header.strip().lower()
        if self.port is None:                                   # a server built without a port (programs, tests)
            return re.fullmatch(r"(127\.0\.0\.1|localhost|\[::1\])(:\d{1,5})?", value) is not None
        return value in {f"127.0.0.1:{self.port}", f"localhost:{self.port}", f"[::1]:{self.port}"}

    def origin_allowed(self, origin: str | None) -> bool:
        """True if the Origin header is absent or names exactly this server: scheme http, a loopback host, the port."""
        if origin is None:
            return True
        m = re.match(r"^http://([^/]+)$", origin.strip())
        return bool(m) and self.host_allowed(m.group(1))


def split_host(value: str) -> tuple[str | None, int | None]:
    """Split a Host header into host name and port. Returns (None, None) for a malformed header."""
    value = value.strip()
    m = re.match(r"^(\[[0-9a-fA-F:.]+\]|[^:\[\]]+)(?::(\d{1,5}))?$", value)
    if not m:
        return None, None
    host = m.group(1)
    port = int(m.group(2)) if m.group(2) else None
    if host.startswith("["):
        host = host[1:-1]
    return host, port


class PayloadTooLarge(Exception):
    """A request body is larger than its limit."""


class SecurityMiddleware:
    """ASGI middleware applying the host check, the access key, the origin check, size limits and headers.

    It is written against the bare ASGI interface rather than as a Starlette ``BaseHTTPMiddleware`` so that
    streamed responses (server-sent events, downloads) pass through unchanged.
    """

    def __init__(self, app, config: SecurityConfig):
        self.app = app
        self.config = config

    async def __call__(self, scope, receive, send):
        if scope["type"] not in ("http", "websocket"):
            await self.app(scope, receive, send)
            return
        cfg = self.config
        headers = _headers(scope)
        path = scope.get("path", "")

        if not cfg.host_allowed(headers.get("host")):
            await _plain(send, 403, "This server answers only requests addressed to 127.0.0.1 or localhost.")
            return
        method = scope.get("method", "GET")
        if not cfg.origin_allowed(headers.get("origin")):
            await _plain(send, 403, "Requests from other web pages are not accepted.")
            return
        if path.startswith("/api") and path not in cfg.open_paths:
            if not cfg.check_token(headers.get(TOKEN_HEADER)):
                await _json(send, 401, {"detail": "This page has no access. Press Enter in the terminal where "
                                                  "LegendPlex Analyzer runs, and open the new address it prints."})
                return
            if method == "OPTIONS":
                await _json(send, 405, {"detail": "Cross-origin requests are not supported."})
                return

        limit = cfg.limits.upload_total if path in cfg.upload_paths else cfg.limits.body
        declared = headers.get("content-length")
        if declared is not None:
            try:
                if int(declared) > limit:
                    await _json(send, 413, {"detail": _too_large(limit)})
                    return
            except ValueError:
                await _json(send, 400, {"detail": "The Content-Length header is not a number."})
                return

        received = 0

        async def limited_receive():
            nonlocal received
            message = await receive()
            if message.get("type") == "http.request":
                received += len(message.get("body", b""))
                if received > limit:
                    raise PayloadTooLarge()
            return message

        started = False
        is_api = path.startswith("/api")

        async def secured_send(message):
            nonlocal started
            if message["type"] == "http.response.start":
                started = True
                present = {k.lower() for k, _ in message.get("headers", [])}
                extra = []
                if b"content-security-policy" not in present:
                    extra.append((b"content-security-policy", APP_CSP.encode()))
                for k, v in COMMON_HEADERS.items():
                    if k.encode() not in present:
                        extra.append((k.encode(), v.encode()))
                if b"cache-control" not in present:
                    extra.append((b"cache-control", b"no-store" if is_api else b"no-cache"))
                message = dict(message)
                message["headers"] = list(message.get("headers", [])) + extra
            await send(message)

        try:
            await self.app(scope, limited_receive, secured_send)
        except PayloadTooLarge:
            if not started:
                await _json(send, 413, {"detail": _too_large(limit)})


def _too_large(limit: int) -> str:
    return f"The request is larger than the limit of {limit / MiB:,.0f} MiB."


def _headers(scope) -> dict[str, str]:
    out: dict[str, str] = {}
    for k, v in scope.get("headers", []):
        key = k.decode("latin-1").lower()
        val = v.decode("latin-1")
        out[key] = val
    return out


async def _respond(send, status: int, body: bytes, content_type: bytes):
    headers = [(b"content-type", content_type), (b"content-length", str(len(body)).encode()),
               (b"content-security-policy", APP_CSP.encode()), (b"cache-control", b"no-store")]
    headers += [(k.encode(), v.encode()) for k, v in COMMON_HEADERS.items()]
    await send({"type": "http.response.start", "status": status, "headers": headers})
    await send({"type": "http.response.body", "body": body})


async def _plain(send, status: int, text: str):
    await _respond(send, status, text.encode(), b"text/plain; charset=utf-8")


async def _json(send, status: int, obj):
    await _respond(send, status, json.dumps(obj).encode(), b"application/json")


# --------------------------------------------------------------------------------------------------------------
# Paths and file names
# --------------------------------------------------------------------------------------------------------------
_WINDOWS_RESERVED = {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)), *(f"LPT{i}" for i in range(1, 10))}


def safe_filename(name: str, default: str = "file") -> str:
    """Reduce an uploaded or user-supplied name to a plain file name that is valid on Windows, macOS and Linux.

    Directory parts are removed, so that a name such as ``../../x.fcs`` or ``C:\\x\\y.fcs`` becomes ``x.fcs``
    or ``y.fcs``. Control characters and characters that Windows forbids are replaced by ``_``.
    """
    name = unicodedata.normalize("NFC", str(name or ""))
    name = re.split(r"[\\/]", name)[-1]
    name = "".join("_" if (ord(ch) < 32 or ch in '<>:"|?*') else ch for ch in name)
    name = name.strip().lstrip(".").rstrip(". ")
    if len(name) > 180:
        stem, dot, ext = name.rpartition(".")
        name = (stem[: 180 - len(ext) - 1] + "." + ext) if dot and len(ext) <= 10 else name[:180]
    if not name or name.split(".")[0].upper() in _WINDOWS_RESERVED:
        name = f"{default}_{name}" if name else default
    return name


def safe_join(base: str | os.PathLike, *parts: str) -> Path:
    """Join ``parts`` to ``base`` and refuse the result if it would lie outside ``base``.

    Symbolic links are resolved before the comparison, so a link inside ``base`` that points elsewhere is
    refused as well.
    """
    root = Path(base).resolve()
    target = root.joinpath(*parts).resolve()
    try:
        target.relative_to(root)
    except ValueError:
        raise PermissionError(f"The path {target} lies outside the folder {root}.") from None
    return target


def is_within(base: str | os.PathLike, path: str | os.PathLike) -> bool:
    try:
        Path(path).resolve().relative_to(Path(base).resolve())
        return True
    except ValueError:
        return False


def unique_name(folder: Path, name: str, taken: Iterable[str] = ()) -> str:
    """``name`` or, if a file of that name exists in ``folder`` (case-insensitively), ``name`` with a number."""
    used = {n.lower() for n in taken} | {p.name.lower() for p in folder.iterdir()} if folder.exists() else set(
        n.lower() for n in taken)
    if name.lower() not in used:
        return name
    stem, dot, ext = name.rpartition(".")
    if not dot:
        stem, ext = name, ""
    i = 2
    while True:
        candidate = f"{stem} ({i}){'.' + ext if ext else ''}"
        if candidate.lower() not in used:
            return candidate
        i += 1
