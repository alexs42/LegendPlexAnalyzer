"""Provider that runs the Codex command-line program headless with the user's own sign-in.

``codex exec`` is started in an empty temporary folder, without saving a session, with the plots attached as
image files, the answer schema given with ``--output-schema`` and the last message written to a file. The
model and the reasoning effort are those of the user's own Codex settings. The permissions are not: for this call
Codex is started read-only (it can change no file, and the commands it runs have no network access) and may not
ask for more, because the application needs nothing from it but an answer. Other uses of Codex on the same
computer are not affected. Access keys that would bill a metered account are removed from the child's environment, so
that the user's subscription is used.
"""
from __future__ import annotations

import base64
import json
from pathlib import Path

from ..usage import OUTSIDE
from .base import Options, Provider, ProviderError, Reply, read_answer, short_error, system_text, transcript
from .cli_common import Workspace, find_program, quick_run, run_child

try:
    import tomllib
except ImportError:  # Python 3.10
    tomllib = None


# Permissions of Codex when the application calls it: read-only, without asking for more.
READ_ONLY = ("--sandbox", "read-only", "-c", 'approval_policy="never"')


class CodexCLIProvider(Provider):
    name = "codex_cli"
    label = "Codex (command-line program, your own sign-in)"

    def program(self) -> str | None:
        return find_program("codex", self.settings.get("program"))

    def location(self) -> str:
        return OUTSIDE

    def parallel(self) -> int:
        return int(self.settings.get("parallel") or 2)

    def configured_model(self) -> str:
        """The model named in the user's Codex settings, for display only."""
        path = Path.home() / ".codex" / "config.toml"
        if tomllib is None or not path.exists():
            return "the model in your Codex settings"
        try:
            with open(path, "rb") as fh:
                cfg = tomllib.load(fh)
        except (OSError, ValueError):
            return "the model in your Codex settings"
        model = cfg.get("model") or "the default model"
        effort = cfg.get("model_reasoning_effort")
        return f"{model}" + (f" ({effort} reasoning, from your Codex settings)" if effort else " (from your Codex settings)")

    def status(self) -> dict:
        base = {"provider": self.name, "label": self.label, "location": OUTSIDE}
        prog = self.program()
        if not prog:
            return {**base, "ready": False, "installed": False, "signed_in": False,
                    "message": "The Codex program is not installed on this computer."}
        code, out = quick_run([prog, "login", "status"])
        text = out.lower()
        if "chatgpt" in text and "logged in" in text:
            return {**base, "ready": True, "installed": True, "signed_in": True, "model": self.configured_model(),
                    "message": "Codex is installed and signed in with a ChatGPT subscription. It uses "
                               f"{self.configured_model()}."}
        if "api key" in text and "logged in" in text:
            return {**base, "ready": True, "installed": True, "signed_in": True, "metered": True,
                    "message": "Codex is signed in with an access key, so every request is billed to that key."}
        return {**base, "ready": False, "installed": True, "signed_in": False,
                "message": "Codex is installed but not signed in. Run 'codex login' in a terminal."}

    def model_key(self, model: str | None = None) -> str:
        return "codex:" + self.configured_model()

    def thinking_levels(self, model: str | None = None) -> dict:
        return {level: "Codex settings" for level in ("off", "low", "high", "max")}

    def models(self, refresh: bool = False) -> list[dict]:
        return [{"id": "codex-settings", "name": self.configured_model(), "vision": True, "recommended": True}]

    def request_document(self, messages, schema, options):
        from .base import data_url
        text, images = transcript(messages)
        instructions = system_text(messages)
        prompt = (instructions + "\n\n" if instructions else "") + \
            "Work only from the text and images in this message. Do not run commands, read files or search the " \
            "web.\n\n" + text
        return {"body": prompt, "schema": json.dumps(schema) if schema is not None else "",
                "images": [data_url(im["png"]) for im in images]}

    def _complete(self, messages, schema, options: Options) -> Reply:
        prog = self.program()
        if not prog:
            raise ProviderError("The Codex program is not installed on this computer.", "not_installed")
        document = self.request_document(messages, schema, options)
        self.require_confirmation(document, options)
        prompt = document["body"]
        with Workspace("lpa-codex-") as ws:
            args = [prog, "exec", "--ephemeral", "--skip-git-repo-check", "--color", "never", "--json",
                    *READ_ONLY, "-C", str(ws), "-o", str(ws / "answer.txt")]
            if schema is not None:
                (ws / "schema.json").write_bytes(document["schema"].encode("utf-8"))
                args += ["--output-schema", str(ws / "schema.json")]
            for i, url in enumerate(document["images"]):
                p = ws / f"figure_{i + 1}.png"
                p.write_bytes(base64.b64decode(url.partition(",")[2]))
                args += ["--image", str(p)]
            code, out, err, seconds = run_child(args, prompt, ws, options, label="Codex")
            answer_path = ws / "answer.txt"
            answer = answer_path.read_text(encoding="utf-8") if answer_path.exists() else ""
        usage = _usage_from_events(out)
        if code != 0 and not answer.strip():
            combined = (err + "\n" + out).lower()
            if "login" in combined or "unauthorized" in combined or "401" in combined:
                raise ProviderError("Codex is not signed in. Run 'codex login' in a terminal.", "not_signed_in",
                                    short_error(err))
            if "usage limit" in combined or "rate limit" in combined:
                raise ProviderError("The Codex usage limit has been reached. Try again later.", "refused",
                                    short_error(err))
            raise ProviderError("Codex stopped without an answer.", "server_error", short_error(err or out))
        value, problems = read_answer(answer, schema)
        return Reply(json=value, text=answer, usage=usage, seconds=seconds, model="codex: " + self.configured_model(),
                     thinking="Codex settings", notes=[], problems=problems)


def _usage_from_events(stdout: str) -> dict:
    usage: dict = {}
    for line in stdout.splitlines():
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            ev = json.loads(line)
        except ValueError:
            continue
        u = ev.get("usage") if isinstance(ev, dict) else None
        if isinstance(u, dict):
            usage = {"prompt_tokens": u.get("input_tokens"), "completion_tokens": u.get("output_tokens"),
                     "reasoning_tokens": u.get("reasoning_output_tokens"),
                     "cached_tokens": u.get("cached_input_tokens")}
    return {k: v for k, v in usage.items() if v is not None}

