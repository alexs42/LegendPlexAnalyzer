"""Provider that runs the Claude Code command-line program headless with the user's own sign-in.

``claude -p`` is started in an empty temporary folder with its own system prompt, without tools, without
saving a session, without any MCP server, hook, command or project setting, and without the user's CLAUDE.md
files and automatic memory (only project settings are read, from the empty folder, and both are switched off
explicitly as well). Claude Code itself still adds a short description of the environment and of the signed-in
account to the first message; this goes only to the provider of the user's own subscription. The conversation is
sent as one
message in the stream-JSON input format, with the plots as base64 image blocks, and the answer schema is given
with ``--json-schema``. Access keys that would bill a metered account are removed from the child's environment,
so that the user's subscription is used.
"""
from __future__ import annotations

import base64
import json

from ..usage import OUTSIDE
from .base import Options, Provider, ProviderError, Reply, read_answer, short_error, system_text, transcript
from .cli_common import Workspace, find_program, quick_run, run_child

ALIASES = ("sonnet", "opus", "haiku", "fable")
EFFORT = {"low": "low", "high": "high", "max": "max"}


class ClaudeCLIProvider(Provider):
    name = "claude_cli"
    label = "Claude Code (command-line program, your own sign-in)"

    def program(self) -> str | None:
        return find_program("claude", self.settings.get("program"))

    def location(self) -> str:
        return OUTSIDE

    def parallel(self) -> int:
        return int(self.settings.get("parallel") or 2)

    def status(self) -> dict:
        base = {"provider": self.name, "label": self.label, "location": OUTSIDE}
        prog = self.program()
        if not prog:
            return {**base, "ready": False, "installed": False, "signed_in": False,
                    "message": "The Claude Code program is not installed on this computer."}
        code, out = quick_run([prog, "auth", "status"])
        info = {}
        try:
            info = json.loads(out[out.find("{"):]) if "{" in out else {}
        except ValueError:
            info = {}
        if info.get("loggedIn"):
            method = str(info.get("authMethod") or "")
            if "api" in method.lower() and "key" in method.lower():
                return {**base, "ready": True, "installed": True, "signed_in": True, "metered": True,
                        "message": "Claude Code is signed in with an access key, so every request is billed to it."}
            return {**base, "ready": True, "installed": True, "signed_in": True,
                    "message": "Claude Code is installed and signed in with a Claude subscription."}
        return {**base, "ready": False, "installed": True, "signed_in": False,
                "message": "Claude Code is installed but not signed in. Run 'claude' in a terminal and sign in."}

    def model_key(self, model: str | None = None) -> str:
        return "claude:" + (model if model in ALIASES else (self.settings.get("model") or "sonnet"))

    def models(self, refresh: bool = False) -> list[dict]:
        notes = {"sonnet": "Balanced speed and quality (default).", "opus": "Most capable; slower.",
                 "haiku": "Fastest; least capable.", "fable": "Most capable model of the subscription."}
        return [{"id": a, "name": a.capitalize(), "vision": True, "recommended": a == "sonnet", "note": notes[a]}
                for a in ALIASES]

    def thinking_levels(self, model: str | None = None) -> dict:
        return {"off": "off", "low": "low", "high": "high", "max": "max"}

    def request_document(self, messages, schema, options):
        text, images = transcript(messages)
        system = system_text(messages) or "Answer the question."
        content = [{"type": "text", "text": text}]
        for img in images:
            content.append({"type": "image", "source": {"type": "base64", "media_type": "image/png",
                                                        "data": base64.b64encode(img["png"]).decode("ascii")}})
        line = json.dumps({"type": "user", "message": {"role": "user", "content": content}}, ensure_ascii=False) + "\n"
        return {"body": line, "system": system,
                "schema": json.dumps(schema, separators=(",", ":")) if schema is not None else ""}

    def _complete(self, messages, schema, options: Options) -> Reply:
        prog = self.program()
        if not prog:
            raise ProviderError("The Claude Code program is not installed on this computer.", "not_installed")
        model = options.model if options.model in ALIASES else (self.settings.get("model") or "sonnet")
        document = self.request_document(messages, schema, options)
        self.require_confirmation(document, options)
        line, system = document["body"], document["system"]
        env_extra = {"CLAUDE_CODE_DISABLE_CLAUDE_MDS": "1", "CLAUDE_CODE_DISABLE_AUTO_MEMORY": "1"}
        settings = {"disableAllHooks": True}
        if options.thinking == "off":
            env_extra.update({"MAX_THINKING_TOKENS": "0", "CLAUDE_CODE_DISABLE_THINKING": "1",
                              "CLAUDE_CODE_DISABLE_ADAPTIVE_THINKING": "1"})
            settings["alwaysThinkingEnabled"] = False
        args = [prog, "-p", "--input-format", "stream-json", "--output-format", "stream-json", "--verbose",
                "--tools", "", "--no-session-persistence", "--strict-mcp-config", "--disable-slash-commands",
                "--setting-sources", "project", "--settings", json.dumps(settings),
                "--system-prompt", system, "--model", model]
        if options.thinking != "off":
            args += ["--effort", EFFORT[options.thinking]]
        if schema is not None:
            args += ["--json-schema", document["schema"]]
        with Workspace("lpa-claude-") as ws:
            code, out, err, seconds = run_child(args, line, ws, options, env_extra, label="Claude Code")
        result, used_model = None, model
        for raw in out.splitlines():
            raw = raw.strip()
            if not raw.startswith("{"):
                continue
            try:
                ev = json.loads(raw)
            except ValueError:
                continue
            if ev.get("type") == "system" and ev.get("subtype") == "init":
                used_model = ev.get("model") or used_model
            if ev.get("type") == "result":
                result = ev
        if result is None:
            combined = (err + out).lower()
            if "login" in combined or "auth" in combined:
                raise ProviderError("Claude Code is not signed in. Run 'claude' in a terminal and sign in.",
                                    "not_signed_in", short_error(err))
            raise ProviderError("Claude Code stopped without an answer.", "server_error", short_error(err or out))
        if result.get("is_error"):
            message = str(result.get("result") or result.get("subtype") or "")
            low = message.lower()
            if "limit" in low:
                raise ProviderError("The Claude usage limit has been reached. Try again later.", "refused",
                                    short_error(message))
            raise ProviderError("Claude Code reported an error.", "server_error", short_error(message))
        u = result.get("usage") or {}
        usage = {"prompt_tokens": (u.get("input_tokens") or 0) + (u.get("cache_read_input_tokens") or 0)
                 + (u.get("cache_creation_input_tokens") or 0),
                 "completion_tokens": u.get("output_tokens")}
        if result.get("total_cost_usd") is not None:
            usage["notional_cost_usd"] = result["total_cost_usd"]
        structured = result.get("structured_output")
        answer_text = result.get("result") or ""
        if schema is not None and isinstance(structured, dict):
            value, problems = structured, []
            from .base import validate
            problems = validate(value, schema)
            answer_text = json.dumps(structured)
        else:
            value, problems = read_answer(answer_text, schema)
        return Reply(json=value, text=answer_text, usage=usage, seconds=seconds, model=used_model,
                     thinking=options.thinking, notes=[], problems=problems)
