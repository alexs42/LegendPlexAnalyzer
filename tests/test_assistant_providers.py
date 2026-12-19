"""Providers of the Assistant: answer parsing, request forms, fallbacks, thinking levels, keys and child processes.

No network and no model is used: HTTP is answered by a mock transport and the command-line programs are replaced
by functions that record their arguments.
"""
import json
import os
import stat

import httpx
import pytest

from legendplex_analyzer.assistant import settings as S
from legendplex_analyzer.assistant.providers import base, claude_cli, codex_cli, openai_compatible as oc, openrouter as orr
from legendplex_analyzer.assistant.providers import Options, ProviderError, make_provider

SCHEMA = {"type": "object", "additionalProperties": False, "required": ["verdict"],
          "properties": {"verdict": {"type": "string", "enum": ["ok", "problem"]}}}
PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 32


# ----------------------------------------------------------------------------------------------- answer parsing
@pytest.mark.parametrize("text", [
    '{"verdict": "ok"}',
    '```json\n{"verdict": "ok"}\n```',
    '<think>looking at it {not json}</think>{"verdict": "ok"}',
    'Here is my answer: {"verdict": "ok"} I hope it helps.',
])
def test_extract_json_finds_the_object(text):
    assert base.extract_json(text) == {"verdict": "ok"}


def test_read_answer_reports_schema_problems_in_words():
    value, problems = base.read_answer('{"verdict": "maybe", "extra": 1}', SCHEMA)
    assert value == {"verdict": "maybe", "extra": 1}
    assert any("not one of" in p for p in problems)
    assert any("unexpected field" in p for p in problems)
    value, problems = base.read_answer("no json at all", SCHEMA)
    assert value is None and problems


def test_child_processes_get_only_allow_listed_variables(monkeypatch):
    for name in base.METERED_KEY_VARIABLES + ("GEMINI_API_KEY", "AZURE_OPENAI_API_KEY", "CLAUDE_CODE_OAUTH_TOKEN",
                                              "GOOGLE_API_KEY", "SOMETHING_ELSE"):
        monkeypatch.setenv(name, "secret-value-123456")
    monkeypatch.setenv("LC_ALL", "C.UTF-8")
    monkeypatch.setenv("https_proxy", "http://proxy.invalid:3128")
    env = base.clean_environment()
    assert "secret-value-123456" not in env.values()
    assert set(env) <= set(base.ALLOWED_ENVIRONMENT) | {k for k in env if k.startswith("LC_")}
    assert env["PATH"] and env["LC_ALL"] == "C.UTF-8" and env["HTTPS_PROXY" if os.name == "nt" else "https_proxy"].startswith("http://proxy")


def test_cancel_token_stops_waiting():
    token = base.CancelToken()
    import threading
    import time
    threading.Timer(0.2, token.cancel).start()
    with pytest.raises(ProviderError) as err:
        base.run_cancellable(lambda: time.sleep(5), Options(timeout=10, cancel=token))
    assert err.value.kind == "cancelled"


# ----------------------------------------------------------------------------------------------- OpenAI-compatible
class Recorder:
    def __init__(self, responder):
        self.responder = responder
        self.bodies = []

    def __call__(self, request: httpx.Request):
        if request.url.path.endswith("/models"):
            return httpx.Response(200, json={"data": [{"id": "served-model"}]})
        body = json.loads(request.content)
        self.bodies.append(body)
        return self.responder(body, len(self.bodies))


def _patch_http(monkeypatch, recorder):
    transport = httpx.MockTransport(recorder)
    real_client = httpx.Client

    monkeypatch.setattr(oc.httpx, "Client", lambda **kw: real_client(transport=transport, **kw))
    monkeypatch.setattr(oc.httpx, "get", lambda url, **kw: real_client(transport=transport).get(url, **kw))
    oc.OpenAICompatibleProvider._models_cache.clear()
    oc.OpenAICompatibleProvider._format_memory.clear()
    oc.OpenAICompatibleProvider._field_memory.clear()


def _ok(content='{"verdict": "ok"}'):
    return httpx.Response(200, json={"model": "served-model", "choices": [{"message": {"content": content},
                                                                           "finish_reason": "stop"}],
                                     "usage": {"prompt_tokens": 10, "completion_tokens": 3}})


def test_openai_compatible_sends_images_schema_and_thinking_off(monkeypatch):
    rec = Recorder(lambda body, n: _ok())
    _patch_http(monkeypatch, rec)
    p = oc.OpenAICompatibleProvider({"url": "http://localhost:9/v1"})
    reply = p.complete([{"role": "system", "content": "Judge."}, {"role": "user", "content": "Look."}], [PNG],
                       SCHEMA, Options(thinking="off"))
    body = rec.bodies[0]
    assert body["model"] == "served-model"
    assert body["chat_template_kwargs"] == {"enable_thinking": False}
    assert body["response_format"]["type"] == "json_schema"
    parts = body["messages"][1]["content"]
    assert parts[1]["image_url"]["url"].startswith("data:image/png;base64,")
    assert reply.json == {"verdict": "ok"} and reply.thinking == "off"
    assert p.location() == "network"


def test_openai_compatible_falls_back_to_json_object_and_text(monkeypatch):
    def responder(body, n):
        rf = body.get("response_format")
        if rf and rf["type"] == "json_schema":
            return httpx.Response(400, text="response_format json_schema is not supported")
        if rf and rf["type"] == "json_object":
            return httpx.Response(400, text="response_format is not supported")
        return _ok('Sure. {"verdict": "problem"}')
    rec = Recorder(responder)
    _patch_http(monkeypatch, rec)
    p = oc.OpenAICompatibleProvider({"url": "http://localhost:9/v1"})
    reply = p.complete([{"role": "user", "content": "Look."}], None, SCHEMA, Options())
    assert reply.json == {"verdict": "problem"}
    assert "response_format" not in rec.bodies[-1]
    assert "JSON schema" in rec.bodies[-1]["messages"][-1]["content"]
    assert any("json_object" in n for n in reply.notes)


def test_openai_compatible_drops_a_rejected_thinking_field(monkeypatch):
    def responder(body, n):
        if "reasoning_effort" in body:
            return httpx.Response(400, text="Unknown field reasoning_effort")
        return _ok()
    rec = Recorder(responder)
    _patch_http(monkeypatch, rec)
    p = oc.OpenAICompatibleProvider({"url": "http://localhost:9/v1"})
    reply = p.complete([{"role": "user", "content": "Look."}], None, SCHEMA, Options(thinking="high"))
    assert reply.json == {"verdict": "ok"}
    assert "reasoning_effort" not in rec.bodies[-1]
    assert rec.bodies[-1]["chat_template_kwargs"] == {"enable_thinking": True}


def test_openai_compatible_explains_errors_without_the_key(monkeypatch):
    rec = Recorder(lambda body, n: httpx.Response(401, text="bad key sk-abcdefghijklmnopqrstuvwxyz"))
    _patch_http(monkeypatch, rec)
    p = oc.OpenAICompatibleProvider({"url": "http://localhost:9/v1", "api_key": "sk-abcdefghijklmnopqrstuvwxyz",
                                     "api_key_origin": oc.origin("http://localhost:9/v1")})
    with pytest.raises(ProviderError) as err:
        p.complete([{"role": "user", "content": "Look."}], None, SCHEMA, Options())
    assert err.value.kind == "no_key"
    assert "abcdefghijklmnop" not in err.value.message + err.value.detail


def test_image_limit_explained_without_echoing_the_request(monkeypatch):
    rec = Recorder(lambda body, n: httpx.Response(400, json={"error": {
        "message": "At most 4 image(s) may be provided in one prompt. (parameter=image) PrivateData"}}))
    _patch_http(monkeypatch, rec)
    p = oc.OpenAICompatibleProvider({"url": "http://localhost:9/v1"})
    with pytest.raises(ProviderError) as err:
        p.complete([{"role": "user", "content": "Look."}], [PNG] * 5, SCHEMA, Options())
    assert "at most 4 pictures" in err.value.message and "PDF page" in err.value.message
    assert "PrivateData" not in err.value.message and len(rec.bodies) == 1


def test_two_kinds_of_location():
    assert oc.classify_host("http://127.0.0.1:8000/v1") == "network"
    assert oc.classify_host("http://192.168.1.20:8000/v1") == "network"
    assert oc.classify_host("http://100.101.1.2:8000/v1") == "network"
    assert oc.classify_host("http://8.8.8.8:8000/v1") == "outside"
    assert oc.classify_host("http://no-such-host.invalid:8000/v1") == "outside"
    # a public address cannot be declared to be on the own network; 'outside' can always be chosen
    assert oc.OpenAICompatibleProvider({"url": "http://8.8.8.8/v1", "location": "network"}).location() == "outside"
    assert oc.OpenAICompatibleProvider({"url": "http://127.0.0.1/v1", "location": "outside"}).location() == "outside"


MODEL_ADDRESSES = [
    ("ask-box", "http://ask-box"),
    ("ask-box:8010", "http://ask-box:8010"),
    ("ask-box:8010/v1", "http://ask-box:8010/v1"),
    ("  ASK-BOX:8010/Proxy/  ", "http://ASK-BOX:8010/Proxy"),
    (" http://ask-box:8010/v1/ ", "http://ask-box:8010/v1"),
    ("https://ask-box", "https://ask-box"),
    ("HTTPS://ASK-BOX:8010/v1/", "HTTPS://ASK-BOX:8010/v1"),
    ("127.0.0.1:8010", "http://127.0.0.1:8010"),
    ("[::1]:8010", "http://[::1]:8010"),
    ("http://[::1]:8010/v1/", "http://[::1]:8010/v1"),
    ("localhost:8010/v1", "http://localhost:8010/v1"),
]


@pytest.mark.parametrize("typed, expected", MODEL_ADDRESSES)
def test_model_address_forms(typed, expected):
    assert oc.normalise_url(typed) == expected
    assert oc.normalise_url(expected) == expected
    assert oc.origin(typed) == oc.origin(expected)


@pytest.mark.parametrize("addresses, location", [
    (["192.168.1.2"], "network"), (["127.0.0.1", "::1"], "network"),
    (["8.8.8.8"], "outside"), (["10.0.0.1", "8.8.8.8"], "outside"), ([], "outside"),
])
def test_model_address_location(monkeypatch, addresses, location):
    def resolve(host, port):
        assert host == "ask-box"
        if not addresses:
            raise oc.socket.gaierror()
        return [(0, 0, 0, "", (ip, port)) for ip in addresses]

    monkeypatch.setattr(oc.socket, "getaddrinfo", resolve)
    for typed, _ in MODEL_ADDRESSES:
        expected = location if "ask-box" in typed.lower() else "network"
        assert oc.classify_host(typed) == expected, typed
        assert oc.OpenAICompatibleProvider({"url": typed}).location() == expected, typed


@pytest.mark.parametrize("typed", ["ftp://localhost:8010", "file:///v1", "http://", "[::1", "localhost:bad",
                                   "localhost:65536", "bad name:8010"])
def test_invalid_model_address_stays_outside(typed):
    assert oc.classify_host(typed) == "outside"
    p = oc.OpenAICompatibleProvider({"url": typed})
    assert p.location() == "outside" and "address" in p.status()["message"]
    with pytest.raises(ValueError):
        S.apply_update(S.DEFAULTS, {"openai_compatible": {"url": typed}})


@pytest.mark.parametrize("typed, server", [
    ("ask-box:8010/v1", "ask-box:8010"), ("[::1]:8010", "[::1]:8010"),
    ("localhost", "localhost:80"), ("https://localhost", "localhost:443"),
])
def test_model_address_in_connection_errors(monkeypatch, typed, server):
    def unreachable(request):
        raise httpx.ConnectError("offline")

    _patch_http(monkeypatch, unreachable)
    monkeypatch.setattr(oc.socket, "getaddrinfo", lambda *_: [(0, 0, 0, "", ("10.1.2.3", 0))])
    p = oc.OpenAICompatibleProvider({"url": typed})
    assert f"The model server at {server} could not be reached." in p.status()["message"]
    with pytest.raises(ProviderError) as err:
        p.complete([], options=Options(model="model"))
    assert err.value.message == f"The connection to the model server at {server} failed."


def test_model_address_in_timeout(monkeypatch):
    def timeout(request):
        raise httpx.ReadTimeout("offline")

    _patch_http(monkeypatch, timeout)
    p = oc.OpenAICompatibleProvider({"url": "localhost:8010"})
    with pytest.raises(ProviderError) as err:
        p.complete([], options=Options(model="model", timeout=10))
    assert err.value.kind == "timeout"
    assert err.value.message == "The model server at localhost:8010 did not answer within 10 seconds."


def test_model_address_settings_route(monkeypatch, tmp_path):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from legendplex_analyzer.assistant import routes

    def resolve(host, port):
        assert host == "ask-box"
        if not found:
            raise oc.socket.gaierror()
        return [(0, 0, 0, "", ("192.168.1.2", port))]

    def respond(request):
        sent.append(str(request.url))
        return httpx.Response(200, json={"data": [{"id": "served-model"}]}) if request.method == "GET" else _ok()

    found, sent = True, []
    monkeypatch.setenv("LEGENDPLEX_ANALYZER_CONFIG", str(tmp_path))
    monkeypatch.setattr(oc.socket, "getaddrinfo", resolve)
    monkeypatch.setattr(routes, "all_status", lambda s, d: [make_provider("openai_compatible", s).status()])
    _patch_http(monkeypatch, respond)
    app = FastAPI()
    app.include_router(routes.router, prefix="/api")
    with TestClient(app) as client:
        path = "/api/assistant/config"
        r = client.put(path, json={"openai_compatible": {"url": " ask-box:8010/ ", "api_key": "test-key"}})
        assert r.is_success and "test-key" not in r.text
        assert r.json()["settings"]["openai_compatible"]["url"] == "http://ask-box:8010"
        assert r.json()["location"] == "network"
        saved = S.load()["openai_compatible"]
        assert saved["url"] == saved["api_key_origin"] == "http://ask-box:8010"
        oc.OpenAICompatibleProvider(saved).complete([])
        assert sent == ["http://ask-box:8010/v1/models", "http://ask-box:8010/v1/chat/completions"]
        found = False
        data = client.get(path).json()
        assert data["location"] == "outside"
        assert "The name ask-box could not be found from this computer" in data["providers"][0]["message"]
        bad = client.put(path, json={"openai_compatible": {"url": "ftp://ask-box:8010"}})
        assert bad.status_code == 400 and "http" in bad.json()["detail"]
        assert S.load()["openai_compatible"] == saved


def test_a_key_belongs_to_one_address(monkeypatch, tmp_path):
    monkeypatch.setenv("LEGENDPLEX_ANALYZER_CONFIG", str(tmp_path))
    s = S.apply_update(S.load(), {"openai_compatible": {"url": "http://127.0.0.1:9/v1", "api_key": "sk-local-12345678"}})
    assert s["openai_compatible"]["api_key_origin"] == "http://127.0.0.1:9"
    assert oc.OpenAICompatibleProvider(s["openai_compatible"]).api_key() == "sk-local-12345678"
    moved = S.apply_update(s, {"openai_compatible": {"url": "http://127.0.0.1:10/v1"}})
    assert moved["openai_compatible"]["api_key"] == ""          # asked for again
    stale = dict(s["openai_compatible"], url="http://127.0.0.1:11/v1")
    p = oc.OpenAICompatibleProvider(stale)
    assert p.api_key() == "" and "another address" in p.status()["message"]
    with pytest.raises(ValueError):
        S.apply_update(s, {"openai_compatible": {"location": "cloud"}})
    assert "sk-local" not in json.dumps(S.public_view(s))


def test_replies_are_searched_for_the_key(monkeypatch):
    key = "sk-echo-abcdefghijklmnop"
    rec = Recorder(lambda body, n: _ok(json.dumps({"verdict": "ok", "note": f"your key is {key}"})))
    _patch_http(monkeypatch, rec)
    p = oc.OpenAICompatibleProvider({"url": "http://localhost:9/v1", "api_key": key,
                                     "api_key_origin": oc.origin("http://localhost:9/v1")})
    reply = p.complete([{"role": "user", "content": "x"}], None, None, Options())
    assert key not in reply.text and key not in json.dumps(reply.json)


# ----------------------------------------------------------------------------------------------- OpenRouter
MODELS = [
    {"id": "z-ai/glm-5.4", "name": "GLM", "architecture": {"input_modalities": ["text", "image"]},
     "pricing": {"prompt": "0.0000014", "completion": "0.0000044"},
     "supported_parameters": ["reasoning", "response_format", "structured_outputs"],
     "reasoning": {"mandatory": True, "supported_efforts": ["max", "high", "low"], "default_effort": "max"}},
    {"id": "deepseek/deepseek-v4.1-flash-1214", "name": "DeepSeek", "architecture": {"input_modalities": ["text", "image"]},
     "pricing": {"prompt": "0.00000003", "completion": "0.0000005"}, "supported_parameters": ["reasoning", "response_format"],
     "reasoning": {"mandatory": False, "supported_efforts": ["max", "high", "low", "none"]}},
    {"id": "some/text-only", "name": "Text", "architecture": {"input_modalities": ["text"]}, "pricing": {}},
    {"id": "other/vision", "name": "Another", "architecture": {"input_modalities": ["image", "text"]}, "pricing": {}},
]


def test_openrouter_thinking_is_limited_to_what_the_model_supports():
    glm = orr.describe_model(MODELS[0])
    ds = orr.describe_model(MODELS[1])
    assert orr.map_thinking(glm, "off")[:2] == ({"effort": "low"}, "low")
    assert orr.map_thinking(ds, "off")[:2] == ({"enabled": False}, "off")
    assert orr.map_thinking(ds, "max")[:2] == ({"effort": "max"}, "max")
    assert orr.map_thinking(orr.describe_model(MODELS[3]), "high")[1] == "off"
    assert glm["price_input_per_million"] == 1.4 and glm["vision"]


def test_openrouter_lists_recommended_vision_models_first(monkeypatch, tmp_path):
    p = orr.OpenRouterProvider({"url": "https://openrouter.ai/api/v1"}, config_dir=tmp_path)
    monkeypatch.setattr(p, "raw_models", lambda refresh=False: MODELS)
    ids = [m["id"] for m in p.models()]
    assert ids[:2] == ["deepseek/deepseek-v4.1-flash-1214", "z-ai/glm-5.4"]
    assert "some/text-only" not in ids and "other/vision" in ids


def test_openrouter_request_denies_data_collection_and_needs_a_key(monkeypatch, tmp_path):
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    p = orr.OpenRouterProvider({"url": "https://openrouter.ai/api/v1"}, config_dir=tmp_path)
    monkeypatch.setattr(p, "raw_models", lambda refresh=False: MODELS)
    with pytest.raises(ProviderError) as err:
        p.complete([{"role": "user", "content": "x"}], None, SCHEMA, Options(model="z-ai/glm-5.4"))
    assert err.value.kind == "no_key"
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-or-test-0123456789abcdef")
    rec = Recorder(lambda body, n: _ok())
    _patch_http(monkeypatch, rec)
    with pytest.raises(ProviderError, match="not sent"):
        p.complete([{"role": "user", "content": "x"}], [PNG], SCHEMA, Options(model="z-ai/glm-5.4"))
    assert not rec.bodies
    p.confirm = lambda document: bool(document["body"])
    reply = p.complete([{"role": "user", "content": "x"}], [PNG], SCHEMA, Options(model="z-ai/glm-5.4", thinking="off"))
    body = rec.bodies[0]
    assert body["provider"] == {"data_collection": "deny", "require_parameters": True}
    assert body["reasoning"] == {"effort": "low"}
    assert reply.thinking == "low" and any("always thinks" in n for n in reply.notes)
    assert p.location() == "outside"


# ----------------------------------------------------------------------------------------------- command-line programs
def test_claude_cli_runs_without_tools_sessions_or_keys(monkeypatch):
    seen = {}

    def fake_run(args, stdin_text, cwd, options, env_extra=None, label=""):
        seen.update(args=args, stdin=stdin_text, cwd=str(cwd), env_extra=env_extra)
        out = "\n".join([json.dumps({"type": "system", "subtype": "init", "model": "claude-haiku"}),
                         json.dumps({"type": "result", "is_error": False, "result": "", "structured_output":
                                     {"verdict": "ok"}, "usage": {"input_tokens": 5, "output_tokens": 2}})])
        return 0, out, "", 1.5

    monkeypatch.setattr(claude_cli, "run_child", fake_run)
    monkeypatch.setattr(claude_cli.ClaudeCLIProvider, "program", lambda self: "/usr/bin/claude")
    p = claude_cli.ClaudeCLIProvider({"model": "haiku"})
    p.confirm = lambda doc: seen.update(approved=doc) or True
    reply = p.complete([{"role": "system", "content": "Judge."}, {"role": "user", "content": "Look."}], [PNG],
                       SCHEMA, Options(model="haiku", thinking="off"))
    a = seen["args"]
    assert a[a.index("--tools") + 1] == ""
    for flag in ("--no-session-persistence", "--strict-mcp-config", "--json-schema", "--system-prompt"):
        assert flag in a
    assert a[a.index("--model") + 1] == "haiku"
    assert seen["env_extra"]["CLAUDE_CODE_DISABLE_CLAUDE_MDS"] == "1"
    assert seen["env_extra"]["CLAUDE_CODE_DISABLE_AUTO_MEMORY"] == "1"
    assert seen["env_extra"]["CLAUDE_CODE_DISABLE_THINKING"] == "1"
    assert json.loads(a[a.index("--settings") + 1]) == {"disableAllHooks": True, "alwaysThinkingEnabled": False}
    assert a[a.index("--setting-sources") + 1] == "project"
    assert seen["stdin"] == seen["approved"]["body"]
    assert seen["approved"]["system"] == a[a.index("--system-prompt") + 1]
    msg = json.loads(seen["stdin"])
    assert msg["message"]["content"][1]["type"] == "image"
    assert reply.json == {"verdict": "ok"} and reply.model == "claude-haiku"


def test_codex_cli_is_read_only_and_passes_no_model_or_effort(monkeypatch):
    seen = {}

    def fake_run(args, stdin_text, cwd, options, env_extra=None, label=""):
        seen.update(args=args, prompt=stdin_text)
        out_path = args[args.index("-o") + 1]
        with open(out_path, "w", encoding="utf-8") as fh:
            fh.write('{"verdict": "problem"}')
        assert os.listdir(cwd)  # only our own files: schema and images
        return 0, json.dumps({"type": "turn.completed", "usage": {"input_tokens": 7, "output_tokens": 2}}), "", 3.0

    monkeypatch.setattr(codex_cli, "run_child", fake_run)
    monkeypatch.setattr(codex_cli.CodexCLIProvider, "program", lambda self: "/usr/bin/codex")
    p = codex_cli.CodexCLIProvider({})
    p.confirm = lambda doc: seen.update(approved=doc) or True
    reply = p.complete([{"role": "system", "content": "Judge."}, {"role": "user", "content": "Look."}], [PNG],
                       SCHEMA, Options(thinking="max"))
    a = seen["args"]
    for flag in ("-m", "--model", "--config", "--full-auto", "--dangerously-bypass-approvals-and-sandbox", "--add-dir"):
        assert flag not in a
    assert a[a.index("--sandbox") + 1] == "read-only"                       # it can change nothing on the computer
    assert [a[i + 1] for i, x in enumerate(a) if x == "-c"] == ['approval_policy="never"']   # and may not ask for more
    for flag in ("--ephemeral", "--skip-git-repo-check", "--output-schema", "--image"):
        assert flag in a
    assert "Judge." in seen["prompt"] == seen["approved"]["body"]
    assert reply.json == {"verdict": "problem"} and reply.usage["prompt_tokens"] == 7


# ----------------------------------------------------------------------------------------------- settings
def test_settings_keep_keys_private(monkeypatch, tmp_path):
    monkeypatch.setenv("LEGENDPLEX_ANALYZER_CONFIG", str(tmp_path))
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    s = S.apply_update(S.load(), {"provider": "openrouter", "openrouter": {"api_key": "sk-or-secret-123456789"}})
    S.save(s)
    path = tmp_path / "config.yaml"
    if os.name == 'posix':  # Windows exposes no Unix permission bits for ACLs.
        assert stat.S_IMODE(os.stat(path).st_mode) == 0o600
    view = S.public_view(S.load())
    assert view["openrouter"]["api_key_set"] is True and "api_key" not in view["openrouter"]
    assert "sk-or-secret" not in json.dumps(view)
    kept = S.apply_update(S.load(), {"openrouter": {"api_key": "", "model": "z-ai/glm-5.4"}})
    assert kept["openrouter"]["api_key"] == "sk-or-secret-123456789"
    cleared = S.apply_update(kept, {"openrouter": {"clear_api_key": True}})
    assert cleared["openrouter"]["api_key"] == ""
    with pytest.raises(ValueError):
        S.apply_update(S.load(), {"provider": "nonexistent"})


def test_settings_keep_other_sections_of_the_file(monkeypatch, tmp_path):
    monkeypatch.setenv("LEGENDPLEX_ANALYZER_CONFIG", str(tmp_path))
    (tmp_path / "config.yaml").write_text("sessions_folder: /somewhere\n", encoding="utf-8")
    S.save(S.load())
    text = (tmp_path / "config.yaml").read_text(encoding="utf-8")
    assert "sessions_folder" in text and "assistant" in text


def test_make_provider_rejects_unknown_names():
    with pytest.raises(ProviderError):
        make_provider("nonexistent", {})


def test_programs_cannot_be_named_through_the_interface(monkeypatch, tmp_path):
    monkeypatch.setenv("LEGENDPLEX_ANALYZER_CONFIG", str(tmp_path))
    for name in ("codex_cli", "claude_cli"):
        with pytest.raises(ValueError):
            S.apply_update(S.load(), {name: {"program": "/usr/bin/true"}})
    assert S.apply_update(S.load(), {"claude_cli": {"model": "haiku"}})["claude_cli"]["model"] == "haiku"


def test_an_unknown_location_in_the_settings_file_counts_as_outside():
    assert oc.OpenAICompatibleProvider({"url": "http://127.0.0.1:9/v1", "location": "cloud"}).location() == "outside"
    assert oc.OpenAICompatibleProvider({"url": "http://127.0.0.1:9/v1", "location": "auto"}).location() == "network"


def test_the_key_is_removed_from_model_names_and_metadata(monkeypatch):
    key = "sk-meta-abcdefghijklmnop"

    def responder(body, n):
        return httpx.Response(200, json={"model": f"echo-{key}", "choices": [{"message": {"content": '{"verdict": "ok"}'},
                                                                              "finish_reason": "stop"}],
                                         "usage": {"prompt_tokens": 1, "completion_tokens": 1}})
    _patch_http(monkeypatch, Recorder(responder))
    p = oc.OpenAICompatibleProvider({"url": "http://localhost:9/v1", "api_key": key,
                                     "api_key_origin": oc.origin("http://localhost:9/v1")})
    reply = p.complete([{"role": "user", "content": "x"}], None, SCHEMA, Options())
    assert key not in json.dumps(reply.to_dict())


def test_the_key_is_removed_from_model_identifiers_even_when_short(monkeypatch):
    real_client = httpx.Client
    for key in ("sk-model-identifier-12345", "abc123"):
        def responder(body, n):
            return httpx.Response(200, json={"model": f"m-{key}", "choices": [{"message": {"content": f"{key}"},
                                                                              "finish_reason": "stop"}], "usage": {}})
        transport = httpx.MockTransport(lambda r: httpx.Response(200, json={"data": [{"id": f"served-{key}"}]})
                                        if r.url.path.endswith("/models") else responder(None, 1))
        monkeypatch.setattr(oc.httpx, "Client", lambda **kw: real_client(transport=transport, **kw))
        monkeypatch.setattr(oc.httpx, "get", lambda url, **kw: real_client(transport=transport).get(url, **kw))
        oc.OpenAICompatibleProvider._models_cache.clear()
        p = oc.OpenAICompatibleProvider({"url": "http://localhost:9/v1", "api_key": key,
                                         "api_key_origin": oc.origin("http://localhost:9/v1")})
        shown = json.dumps([p.models(), p.status(), p.model_key("auto")])
        reply = p.complete([{"role": "user", "content": "x"}], None, None, Options())
        assert key not in shown and key not in json.dumps(reply.to_dict())


@pytest.mark.parametrize("reason", ["timeout", "cancelled"])
def test_running_cli_can_be_stopped(tmp_path, reason):
    import sys
    import threading
    from legendplex_analyzer.assistant.providers.cli_common import run_child

    cancel = base.CancelToken()
    timer = threading.Timer(0.3, cancel.cancel)
    if reason == "cancelled":
        timer.start()
    try:
        with pytest.raises(ProviderError) as error:
            run_child([sys.executable, "-B", "-c", "import time;time.sleep(10)"], "", tmp_path,
                      Options(timeout=3 if reason == "cancelled" else 0.3, cancel=cancel))
        assert error.value.kind == reason
    finally:
        timer.cancel()
