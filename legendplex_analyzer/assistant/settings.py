"""Settings of the Assistant, kept in the user's configuration folder (never in a session or in the program folder).

The settings live under the key ``assistant`` of ``config.yaml`` in the configuration folder of the application,
the same folder that holds its other settings (on Windows under %APPDATA%, elsewhere under $XDG_CONFIG_HOME or
~/.config, in the folder legendplex-analyzer). Other keys of that file are kept unchanged. The file is
written with permissions that let only its owner read it, because it may hold access keys. Access keys are
never returned by ``public_view``.
"""
from __future__ import annotations

import copy
import os
import tempfile
from pathlib import Path

import yaml

from .usage import LOCATION_WORDS

KEY_FIELDS = ("api_key",)

DEFAULTS: dict = {
    "enabled": False,                   # the Assistant is off until the operator switches it on
    "names": "plain",                   # inside the own network: "plain" names or "codes"; outside always codes
    "provider": "openai_compatible",
    "limits": {
        "seconds_per_request": 300,     # one call to the model
        "seconds_per_task": 900,        # one task, including all its calls
        "parallel": 4,                  # calls in parallel when all wells are reviewed
        "cost_per_task_usd": 0.25,      # paid services only; a task stops before it would exceed this
    },
    # Thinking level per provider, for two uses: "thinking" for the checks of gates and curves ("low" is the default
    # where the model check was passed with it) and "chat_thinking" for the conversation (default off).
    # Codex always uses
    # the reasoning effort of the user's own Codex settings.
    "openai_compatible": {"url": "", "model": "auto", "api_key": "", "api_key_origin": "", "location": "auto",
                          "parallel": 4,
                          "thinking": "low", "chat_thinking": "off", "saved": []},
    "openrouter": {"model": "deepseek/deepseek-v4.1-flash-1214", "api_key": "", "data_collection": "deny",
                   "parallel": 4, "thinking": "low", "chat_thinking": "off"},
    "codex_cli": {"program": "", "parallel": 2, "thinking": "low", "chat_thinking": "off"},
    "claude_cli": {"program": "", "model": "sonnet", "parallel": 2, "thinking": "low", "chat_thinking": "off"},
}


def thinking_of(settings: dict, provider: str, chat: bool = False) -> str:
    """The thinking level chosen for a provider: for the checks of gates and curves, or for the conversation
    (``chat``), which has its own setting whatever the setting for the checks (an older single setting for all
    providers still counts for the checks)."""
    section = settings.get(provider) or {}
    if chat:
        return section.get("chat_thinking") or "off"
    return section.get("thinking") or settings.get("thinking") or "low"


def model_of(settings: dict, provider: str) -> str:
    return (settings.get(provider) or {}).get("model") or "auto"


def config_dir() -> Path:
    """The application's settings folder, as the server defines it."""
    from ..server.app import config_dir as application_config_dir
    return Path(application_config_dir())


def _deep_merge(base: dict, extra: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in (extra or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _deep_merge(out[k], v)
        else:
            out[k] = copy.deepcopy(v)
    return out


def _read_file(path: Path) -> dict:
    if not path.exists():
        return {}
    with open(path, encoding="utf-8") as fh:
        data = yaml.safe_load(fh) or {}
    return data if isinstance(data, dict) else {}


def load(directory: Path | None = None) -> dict:
    """The Assistant settings with defaults filled in."""
    directory = directory or config_dir()
    return _deep_merge(DEFAULTS, _read_file(directory / "config.yaml").get("assistant") or {})


def save(settings: dict, directory: Path | None = None) -> None:
    directory = directory or config_dir()
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / "config.yaml"
    data = _read_file(path)
    data["assistant"] = settings
    fd, tmp = tempfile.mkstemp(dir=str(directory), prefix=".config-", suffix=".yaml")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            yaml.safe_dump(data, fh, sort_keys=False, allow_unicode=True)
        os.chmod(tmp, 0o600)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def public_view(settings: dict) -> dict:
    """The settings without access keys; each key is replaced by whether it is set."""
    out = copy.deepcopy(settings)
    for name, section in out.items():
        if isinstance(section, dict):
            for field in KEY_FIELDS:
                if field in section:
                    section[field + "_set"] = bool(section.pop(field))
            if "api_key_origin" in section:
                section["api_key_for"] = section.pop("api_key_origin")
    if os.environ.get("OPENROUTER_API_KEY"):
        out.setdefault("openrouter", {})["api_key_from_environment"] = True
    return out


ALLOWED_TOP = {"enabled", "provider", "thinking", "limits", "openai_compatible", "openrouter", "codex_cli",
               "claude_cli", "names"}


def apply_update(settings: dict, update: dict) -> dict:
    """Merge an update from the interface. An empty access key leaves the stored key; ``clear_api_key`` removes it."""
    from .providers import PROVIDERS, THINKING_LEVELS

    out = copy.deepcopy(settings)
    for key, value in (update or {}).items():
        if key not in ALLOWED_TOP:
            raise ValueError(f"The setting '{key}' does not exist.")
        if key == "provider" and value not in PROVIDERS:
            raise ValueError(f"There is no provider called '{value}'.")
        if key == "names" and value not in ("plain", "codes"):
            raise ValueError("Names are sent either 'plain' or as 'codes'.")
        if key == "thinking" and value not in THINKING_LEVELS:
            raise ValueError("The thinking level must be off, low, high or max.")
        if isinstance(value, dict) and any(k in value and value[k] not in THINKING_LEVELS
                                           for k in ("thinking", "chat_thinking")):
            raise ValueError("The thinking level must be off, low, high or max.")
        if key in ("codex_cli", "claude_cli") and isinstance(value, dict) and "program" in value:
            raise ValueError("The program of a command-line adapter can be named only in the settings file on disk, "
                             "not from the interface.")
        if isinstance(value, dict) and "location" in value and value["location"] not in ("auto", *LOCATION_WORDS):
            raise ValueError("The location must be 'network' or 'outside' (or 'auto' to decide from the address).")
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            section = dict(value)
            clear = section.pop("clear_api_key", False)
            section.pop("api_key_origin", None)          # set here only, from the address the key was entered for
            for field in KEY_FIELDS:
                if field in section and not section[field]:
                    section.pop(field)
            for flag in [k for k in section if k.endswith("_set") or k.endswith("_from_environment")
                         or k == "api_key_for"]:
                section.pop(flag)
            old_url = out[key].get("url")
            out[key] = _deep_merge(out[key], section)
            if key == "openai_compatible":
                from .providers.openai_compatible import normalise_url, origin
                if "url" in section:
                    out[key]["url"] = normalise_url(section["url"])
                if section.get("api_key"):
                    out[key]["api_key_origin"] = origin(out[key].get("url") or "")
                elif "url" in section and origin(out[key]["url"]) != origin(old_url or ""):
                    # A key belongs to one address: when the address changes, it is asked for again.
                    out[key]["api_key"] = ""
                    out[key]["api_key_origin"] = ""
            if clear:
                out[key]["api_key"] = ""
                out[key]["api_key_origin"] = ""
        else:
            out[key] = value
    return out
