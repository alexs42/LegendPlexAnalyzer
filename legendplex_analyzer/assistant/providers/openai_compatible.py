"""Provider for any server that speaks the OpenAI chat-completions protocol, such as a local vLLM server.

The server must offer ``/v1/models`` and ``/v1/chat/completions``. The model ``auto`` means the first model the
server lists. Images are sent as data URLs. The answer format is requested as a JSON schema; a server that
does not accept schemas is asked for a JSON object, and a server that accepts neither is asked for plain text,
from which the JSON object is extracted and checked. Thinking is switched off through the chat template
(``enable_thinking: false``) and set to low, high or max through ``reasoning_effort``; a server that rejects
either field is asked again without it.
"""
from __future__ import annotations

import ipaddress
import json
import re
import socket
import threading
import time
from urllib.parse import urlparse

import httpx

from ..usage import NETWORK, OUTSIDE
from .base import (Options, Provider, ProviderError, Reply, data_url, read_answer, redact_secrets,
                   run_cancellable, scrub, short_error)

FORMATS = ("json_schema", "json_object", "text")


def _request_body(payload, location, on_request):
    """Count the approved bytes once the transport has sent them, even if the reply fails."""
    yield payload
    on_request(location)


def normalise_url(url: str) -> str:
    """Keep the operator's path. Only the provider adds /v1 for requests."""
    if not isinstance(url, str):
        raise ValueError("Enter the model server address as text.")
    url = url.strip()
    if not url:
        return ""
    # Without //, urlparse treats the name in host:port as a scheme.
    if "://" not in url and "@" not in url.partition("/")[0]:
        url = "http://" + url
    if not url.lower().startswith(("http://", "https://")):
        raise ValueError("Use http:// or https:// for the model server address.")
    try:
        u = urlparse(url)
        if not u.hostname or "\\" in url or any(c.isspace() for c in url) or not url.isprintable():
            raise ValueError
    except ValueError:
        raise ValueError("Enter a name or IP address for the model server, for example model-server:8000/v1.") from None
    try:
        if u.port == 0 or u.netloc.endswith(":"):
            raise ValueError
    except ValueError:
        raise ValueError("The port in the model server address must be a number from 1 to 65535.") from None
    return url.rstrip("/")


def classify_host(url: str) -> str:
    """'network' when every address of the host lies on this computer or in a private range, 'outside' otherwise
    (also when the host cannot be resolved)."""
    return _host_location(url)[0]


def _host_location(url: str) -> tuple[str, str]:
    """Location and any problem reading or resolving the address."""
    try:
        host = urlparse(normalise_url(url)).hostname
    except ValueError as exc:
        return OUTSIDE, str(exc)
    if not host:
        return OUTSIDE, ""
    if host in ("localhost", "ip6-localhost"):
        return NETWORK, ""
    try:
        addresses = [ipaddress.ip_address(host)]
    except ValueError:
        addresses = []
        try:
            socket.setdefaulttimeout(2.0)
            for info in socket.getaddrinfo(host, None):
                addresses.append(ipaddress.ip_address(info[4][0].split("%")[0]))
        except (OSError, ValueError):
            addresses = []
        finally:
            socket.setdefaulttimeout(None)
    if not addresses:
        return OUTSIDE, f"The name {host} could not be found from this computer."
    cgnat = ipaddress.ip_network("100.64.0.0/10")
    if all(a.is_loopback or a.is_private or a.is_link_local or (a.version == 4 and a in cgnat) for a in addresses):
        return NETWORK, ""
    return OUTSIDE, ""


def origin(url: str) -> str:
    """Scheme, host and port of an address: the origin an access key belongs to."""
    try:
        u = urlparse(normalise_url(url))
    except ValueError:
        return ""
    port = u.port or (443 if u.scheme == "https" else 80 if u.scheme == "http" else None)
    return f"{u.scheme}://{(u.hostname or '').lower()}:{port}" if u.hostname else ""


def _content_text(content) -> str:
    if content is None:
        return ""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "".join(p.get("text", "") for p in content if isinstance(p, dict))
    return str(content)


class OpenAICompatibleProvider(Provider):
    name = "openai_compatible"
    label = "Model server (OpenAI-compatible, for example vLLM)"
    _models_cache: dict = {}
    _format_memory: dict = {}
    _field_memory: dict = {}
    _lock = threading.Lock()

    def __init__(self, settings: dict | None = None):
        super().__init__(settings)
        self.address_error = ""
        try:
            self.base_url = normalise_url(self.settings.get("url") or "")
        except ValueError as exc:  # An invalid address may already be in the settings file.
            self.base_url = ""
            self.address_error = str(exc)
        if self.base_url and not self.base_url.endswith("/v1"):
            self.base_url = self.base_url + "/v1"

    # ---- description ---------------------------------------------------------------------------------------
    @property
    def _server(self) -> str:
        u = urlparse(self.base_url)
        host = f"[{u.hostname}]" if ":" in u.hostname else u.hostname
        return f"{host}:{u.port or (443 if u.scheme == 'https' else 80)}"

    def api_key(self) -> str:
        """The access key, only for the address it was entered for."""
        key = str(self.settings.get("api_key") or "")
        if key and self.settings.get("api_key_origin") == origin(self.base_url):
            return key
        return ""

    def key_for_other_address(self) -> bool:
        return bool(self.settings.get("api_key")) and self.settings.get("api_key_origin") != origin(self.base_url)

    def headers(self) -> dict:
        h = {"Content-Type": "application/json"}
        key = self.api_key()
        if key:
            h["Authorization"] = f"Bearer {key}"
        return h

    def location(self) -> str:
        """'network' or 'outside'. 'network' only for an address on this computer or in a private range; a
        setting of 'outside' is honoured for any address."""
        return self._location()[0]

    def _location(self) -> tuple[str, str]:
        found, problem = _host_location(self.base_url)
        if self.settings.get("location") not in (None, "", "auto", NETWORK):
            return OUTSIDE, problem  # Explicitly outside or an unknown value in the settings file.
        return found, problem

    def parallel(self) -> int:
        return int(self.settings.get("parallel") or 4)

    def status(self) -> dict:
        if not self.base_url:
            return {"provider": self.name, "label": self.label, "ready": False, "location": OUTSIDE,
                    "message": self.address_error or "No server address is set. Enter the address of the model "
                                                     "server, for example http://model-server:8000/v1."}
        location, problem = self._location()
        if problem:
            return {"provider": self.name, "label": self.label, "ready": False, "location": location, "message": problem}
        if self.key_for_other_address():
            return {"provider": self.name, "label": self.label, "ready": False, "location": location,
                    "message": "The access key was entered for another address. Enter it again for this address."}
        if location != NETWORK:
            return {"provider": self.name, "label": self.label, "ready": True, "location": OUTSIDE,
                    "message": "Each request to this server needs your confirmation."}
        try:
            ids = self._model_ids(refresh=True)
        except ProviderError as exc:
            return {"provider": self.name, "label": self.label, "ready": False, "location": self.location(),
                    "message": exc.message}
        return {"provider": self.name, "label": self.label, "ready": bool(ids), "location": self.location(),
                "message": f"The server answers and offers {len(ids)} model(s)." if ids else
                           "The server answers but offers no model.", "models": scrub(ids, [self.api_key()])}

    def models(self, refresh: bool = False) -> list[dict]:
        key = [self.api_key()]
        return [{"id": scrub(m, key), "name": scrub(m, key), "vision": None, "recommended": i == 0} for i, m in
                enumerate(self._model_ids(refresh=refresh))]

    def models_document(self):
        return {"method": "GET", "endpoint": f"{self.base_url}/models", "body": ""}

    def confirm_models(self, refresh):
        if not refresh:
            raise ProviderError("Review the request for the model list first.", "need_models")
        self.require_confirmation(self.models_document(), Options())

    def _model_ids(self, refresh: bool = False) -> list[str]:
        if not self.base_url:
            raise ProviderError(self.address_error or "No server address is set for the model server.", "bad_request")
        key = self.base_url
        with self._lock:
            cached = self._models_cache.get(key)
        outside = self.location() != NETWORK
        if cached and not refresh and (outside or time.time() - cached[0] < 300):
            return cached[1]
        if outside:
            self.confirm_models(refresh)
        try:
            r = httpx.get(f"{self.base_url}/models", headers=self.headers(), timeout=10.0)
        except httpx.HTTPError as exc:
            raise ProviderError(f"The model server at {self._server} could not be reached. "
                                "Check that it is running and that this computer can reach it.",
                                "unreachable", short_error(exc)) from None
        if r.status_code in (401, 403):
            raise ProviderError("The model server refused the request. Check the access key in the settings.",
                                "no_key")
        if r.status_code >= 400:
            raise ProviderError(f"The model server answered the request for its model list with error "
                                f"{r.status_code}.", "server_error", short_error(r.text))
        try:
            ids = [m["id"] for m in r.json().get("data", [])]
        except (ValueError, KeyError, TypeError, AttributeError):
            raise ProviderError("The model server returned a model list that could not be read.",
                                "server_error") from None
        with self._lock:
            self._models_cache[key] = (time.time(), ids)
        return ids

    def destination(self) -> str:
        return origin(self.base_url) or "no address"

    def model_key(self, model: str | None = None) -> str:
        return scrub(f"{self.base_url}|{self.resolve_model(model)}", [self.api_key()])

    def resolve_model(self, model: str | None) -> str:
        model = model or self.settings.get("model") or "auto"
        if model != "auto":
            return model
        ids = self._model_ids()
        if not ids:
            raise ProviderError("The model server offers no model.", "server_error")
        return ids[0]

    # ---- request ---------------------------------------------------------------------------------------------
    def thinking_fields(self, model: str, level: str) -> tuple[dict, str]:
        """Fields that set the thinking level, and the level that will be used."""
        if level == "off":
            return {"chat_template_kwargs": {"enable_thinking": False}}, "off"
        return {"chat_template_kwargs": {"enable_thinking": True}, "reasoning_effort": level}, level

    def extra_fields(self, model: str) -> dict:
        return {}

    def response_format(self, fmt: str, schema: dict | None) -> dict | None:
        if schema is None or fmt == "text":
            return None
        if fmt == "json_object":
            return {"type": "json_object"}
        return {"type": "json_schema", "json_schema": {"name": "answer", "schema": schema, "strict": True}}

    def initial_format(self, model: str, schema: dict | None) -> str:
        if schema is None:
            return "text"
        return self._format_memory.get((self.base_url, model), "json_schema")

    @staticmethod
    def openai_messages(messages: list[dict], schema: dict | None, fmt: str) -> list[dict]:
        out = []
        for m in messages:
            parts = []
            for p in m["content"]:
                if p["type"] == "text":
                    parts.append({"type": "text", "text": p["text"]})
                elif p["type"] == "image":
                    parts.append({"type": "image_url", "image_url": {"url": data_url(p["png"])}})
            if m["role"] in ("system", "assistant") or all(p["type"] == "text" for p in parts):
                out.append({"role": m["role"], "content": "\n".join(p["text"] for p in parts)})
            else:
                out.append({"role": m["role"], "content": parts})
        if schema is not None and fmt != "json_schema":
            reminder = ("Answer with one JSON object only, without any text before or after it, that follows "
                        "this JSON schema:\n" + json.dumps(schema, separators=(",", ":")))
            if out and out[-1]["role"] == "user":
                out[-1]["content"] = _append_text(out[-1]["content"], reminder)
            else:
                out.append({"role": "user", "content": reminder})
        return out

    def request_document(self, messages, schema, options, *, fmt=None, dropped=None):
        model = self.resolve_model(options.model)
        thinking, used_level = self.thinking_fields(model, options.thinking)
        if dropped is None:
            dropped = self._field_memory.get((self.base_url, model), ())
        fmt = fmt or self.initial_format(model, schema)
        body = {"model": model, "messages": self.openai_messages(messages, schema, fmt),
                "max_tokens": options.output_budget(), "temperature": options.temperature}
        body.update({k: v for k, v in thinking.items() if k not in dropped})
        rf = self.response_format(fmt, schema)
        if rf is not None:
            body["response_format"] = rf
        body.update(self.extra_fields(model))
        body.update(options.extra or {})
        if options.on_delta is not None:
            body.update(stream=True, stream_options={"include_usage": True})
        # Preserve the local protocol. Outside, the UTF-8 preview itself
        # becomes the POST body, including schema, images and options.
        if self.location() == NETWORK:
            text = httpx.Request("POST", self.base_url, json=body).content.decode("utf-8")
        else:
            text = json.dumps(body, ensure_ascii=False, indent=2, allow_nan=False)
        return {"body": text, "endpoint": f"{self.base_url}/chat/completions"}

    def _complete(self, messages: list[dict], schema: dict | None, options: Options) -> Reply:
        if not self.base_url:
            raise ProviderError(self.address_error or "No server address is set for the model server.", "bad_request")
        model = self.resolve_model(options.model)
        thinking, used_level = self.thinking_fields(model, options.thinking)
        dropped = set(self._field_memory.get((self.base_url, model), ()))
        fmt = self.initial_format(model, schema)
        notes: list[str] = []
        client = httpx.Client(timeout=httpx.Timeout(options.timeout, connect=10.0))
        if options.cancel is not None:
            options.cancel.on_cancel(client.close)
        try:
            for _attempt in range(6):
                document = self.request_document(messages, schema, options, fmt=fmt, dropped=dropped)
                payload = document["body"].encode("utf-8")
                headers = self.headers()
                location = self.location()
                if location != NETWORK or self.confirm is not None:
                    self.require_confirmation(document, options)
                if options.on_request:
                    headers["Content-Length"] = str(len(payload))
                    payload = _request_body(payload, location, options.on_request)
                t0 = time.monotonic()
                if options.on_delta is not None:
                    r = run_cancellable(lambda: self._post_stream(client, payload, options.on_delta, headers),
                                        options, client.close)
                else:
                    r = run_cancellable(lambda: client.post(f"{self.base_url}/chat/completions", content=payload,
                                                            headers=headers), options, client.close)
                seconds = time.monotonic() - t0
                if r.status_code == 400 or self._capability_refusal(r):
                    text = r.text.lower()
                    limit = re.search(r"\bat most (\d{1,5}) image(?:s|\(s\))? may be provided", text)
                    if limit:
                        n = int(limit[1])
                        unit = "picture" if n == 1 else "pictures"
                        raise ProviderError(f"This model accepts at most {n} {unit} per request. "
                                            "Select fewer pages or choose another model. "
                                            "Each PDF page counts as one picture.", "bad_request")
                    field = next((f for f in thinking if f not in dropped and
                                  (f in text or (f == "chat_template_kwargs" and "enable_thinking" in text))), None)
                    if field:
                        dropped.add(field)
                        notes.append(f"The server does not accept the field '{field}'; the request was repeated "
                                     "without it.")
                        self._field_memory[(self.base_url, model)] = tuple(dropped)
                        if field == "reasoning_effort":
                            used_level = "default"
                        continue
                    about_format = self._capability_refusal(r) or any(
                        w in text for w in ("response_format", "json_schema", "schema", "guided", "structured",
                                            "json_object", "grammar"))
                    if about_format and fmt != "text" and schema is not None:
                        nxt = FORMATS[FORMATS.index(fmt) + 1]
                        notes.append(f"The server does not accept the answer format '{fmt}'; '{nxt}' was used.")
                        fmt = nxt
                        self._format_memory[(self.base_url, model)] = fmt
                        continue
                    if r.status_code != 400:
                        self._raise_for_status(r, model)
                    if "image" in text and ("support" in text or "multimodal" in text or "vision" in text):
                        raise ProviderError(f"The model '{model}' does not accept images. Choose a model that reads "
                                            "images.", "bad_request", short_error(r.text))
                    raise ProviderError("The model server rejected the request.", "bad_request",
                                        redact_secrets(short_error(r.text), [self.api_key()]))
                self._raise_for_status(r, model)
                return self._reply(r, schema, model, used_level, seconds, notes, fmt)
            raise ProviderError("The model server rejected every form of the request.", "bad_request")
        except (httpx.TimeoutException, ProviderError) as exc:
            if isinstance(exc, ProviderError) and exc.kind != "timeout":
                raise
            raise ProviderError(f"The model server at {self._server} did not answer within "
                                f"{options.timeout:.0f} seconds.", "timeout") from None
        except httpx.HTTPError as exc:
            if options.cancel is not None and options.cancel.cancelled:
                raise ProviderError("The request was cancelled.", "cancelled") from None
            raise ProviderError(f"The connection to the model server at {self._server} failed.",
                                "unreachable", redact_secrets(short_error(exc), [self.api_key()])) from None
        finally:
            client.close()

    def _capability_refusal(self, r: httpx.Response) -> bool:
        """Whether an error means that the request asked for something the service cannot do."""
        return False

    def _raise_for_status(self, r: httpx.Response, model: str) -> None:
        if r.status_code < 400:
            return
        detail = redact_secrets(short_error(r.text), [self.api_key()])
        if r.status_code in (401, 403):
            raise ProviderError("The service refused the access key. Check the key in the settings.", "no_key", detail)
        if r.status_code == 402:
            raise ProviderError("The account has no credit left for this model.", "refused", detail)
        if r.status_code == 404:
            raise ProviderError(f"The service does not offer the model '{model}'.", "bad_request", detail)
        if r.status_code == 413:
            raise ProviderError("The request was too large for the service.", "bad_request", detail)
        if r.status_code == 429:
            raise ProviderError("The service is busy or the request limit was reached. Try again in a minute.",
                                "refused", detail)
        raise ProviderError(f"The model service failed with error {r.status_code}.", "server_error", detail)

    def _post_stream(self, client: httpx.Client, body, on_delta, headers) -> httpx.Response:
        """A streamed request: the content is passed on as it arrives, and the whole reply is returned in the form
        of an ordinary (not streamed) response, so that the rest of the checks stay the same."""
        with client.stream("POST", f"{self.base_url}/chat/completions", content=body, headers=headers) as r:
            if r.status_code >= 400:
                r.read()
                return httpx.Response(r.status_code, content=r.content, headers={"content-type": "application/json"})
            content, reasoning, usage, model, finish = [], [], {}, None, None
            for line in r.iter_lines():
                if not line.startswith("data:"):
                    continue
                data = line[5:].strip()
                if data == "[DONE]":
                    break
                try:
                    ev = json.loads(data)
                except ValueError:
                    continue
                model = ev.get("model") or model
                if ev.get("usage"):
                    usage = ev["usage"]
                for ch in ev.get("choices") or []:
                    delta = ch.get("delta") or {}
                    if delta.get("content"):
                        content.append(delta["content"])
                        try:
                            on_delta("".join(content))
                        except Exception:  # noqa: BLE001 - a failing listener must not stop the answer
                            pass
                    if delta.get("reasoning_content") or delta.get("reasoning"):
                        reasoning.append(delta.get("reasoning_content") or delta.get("reasoning"))
                    finish = ch.get("finish_reason") or finish
        whole = {"model": model, "usage": usage,
                 "choices": [{"message": {"content": "".join(content), "reasoning_content": "".join(reasoning)},
                              "finish_reason": finish}]}
        return httpx.Response(200, json=whole)

    def _reply(self, r: httpx.Response, schema, model, used_level, seconds, notes, fmt) -> Reply:
        try:
            data = r.json()
        except ValueError:
            raise ProviderError("The model service returned an answer that could not be read.", "server_error",
                                short_error(r.text)) from None
        if isinstance(data, dict) and data.get("error"):
            err = data["error"]
            msg = err.get("message") if isinstance(err, dict) else str(err)
            raise ProviderError("The model service reported an error.", "server_error", short_error(msg))
        try:
            choice = data["choices"][0]
            message = choice.get("message") or {}
        except (KeyError, IndexError, TypeError):
            raise ProviderError("The model service returned no answer.", "server_error", short_error(r.text)) from None
        text = scrub(_content_text(message.get("content")), [self.api_key()])
        reasoning = message.get("reasoning_content") or message.get("reasoning") or ""
        usage_in = data.get("usage") or {}
        details = usage_in.get("completion_tokens_details") or {}
        usage = {"prompt_tokens": usage_in.get("prompt_tokens"), "completion_tokens": usage_in.get("completion_tokens"),
                 "reasoning_tokens": details.get("reasoning_tokens"), "reasoning_chars": len(reasoning)}
        if usage_in.get("cost") is not None:
            usage["cost_usd"] = float(usage_in["cost"])
        if not text.strip() and choice.get("finish_reason") == "length":
            raise ProviderError("The model used its whole output allowance before it finished its answer. "
                                "Choose a lower thinking level.", "invalid_answer")
        value, problems = read_answer(text, schema)
        value = scrub(value, [self.api_key()])
        if choice.get("finish_reason") == "length":
            problems.append("The answer was cut off because the model reached its output allowance.")
        if fmt != "json_schema" and schema is not None:
            notes.append(f"Answer format used: {fmt}.")
        key = [self.api_key()]
        return Reply(json=value, text=text, usage=scrub(usage, key), seconds=seconds,
                     model=scrub(str(data.get("model") or model), key), thinking=used_level,
                     notes=scrub(notes, key), problems=scrub(problems, key))


def _append_text(content, text: str):
    if isinstance(content, str):
        return content + "\n\n" + text
    return list(content) + [{"type": "text", "text": text}]
