"""The four ways of reaching a language model, behind one interface (see ``base.Provider``).

* ``openai_compatible``: any server with the OpenAI chat-completions protocol, for example vLLM on this
  computer or on the user's own network.
* ``openrouter``: hosted models on the internet through OpenRouter, with the user's access key.
* ``codex_cli``: the Codex command-line program with the user's own sign-in.
* ``claude_cli``: the Claude Code command-line program with the user's own sign-in.
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from ..usage import LOCATION_WORDS, OUTSIDE
from .base import (THINKING_LEVELS, CancelToken, Options, Provider, ProviderError, Reply,  # noqa: F401
                   extract_json, validate)
from .claude_cli import ClaudeCLIProvider
from .codex_cli import CodexCLIProvider
from .openai_compatible import OpenAICompatibleProvider
from .openrouter import OpenRouterProvider

PROVIDERS = {
    "openai_compatible": OpenAICompatibleProvider,
    "openrouter": OpenRouterProvider,
    "codex_cli": CodexCLIProvider,
    "claude_cli": ClaudeCLIProvider,
}


def make_provider(name: str, assistant_settings: dict, config_dir: Path | None = None) -> Provider:
    if name not in PROVIDERS:
        raise ProviderError(f"There is no provider called '{name}'.", "bad_request")
    settings = dict((assistant_settings or {}).get(name) or {})
    if name == "openrouter":
        return OpenRouterProvider(settings, config_dir=config_dir)
    return PROVIDERS[name](settings)


def all_status(assistant_settings: dict, config_dir: Path | None = None) -> list[dict]:
    """Whether each provider is installed, signed in or reachable, checked in parallel."""
    def one(name):
        try:
            st = make_provider(name, assistant_settings, config_dir).status()
        except ProviderError as exc:
            st = {"provider": name, "ready": False, "message": exc.message}
        except Exception as exc:  # noqa: BLE001 - a status check must never break the settings page
            st = {"provider": name, "ready": False, "message": f"The check failed: {type(exc).__name__}."}
        st.setdefault("label", PROVIDERS[name].label)
        if st.get("location") not in LOCATION_WORDS:
            st["location"] = OUTSIDE
        st["location_words"] = LOCATION_WORDS[st["location"]]
        return st

    with ThreadPoolExecutor(max_workers=len(PROVIDERS)) as pool:
        return list(pool.map(one, PROVIDERS))
