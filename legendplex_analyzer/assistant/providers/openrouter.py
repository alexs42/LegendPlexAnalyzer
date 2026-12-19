"""Provider for OpenRouter, a service that forwards requests to many hosted models.

The model list is read live from OpenRouter (which models accept images, their prices, and the thinking levels
they support) and kept for a day. A short list of recommended recent open-weight models is shown first, but
only while the live list still contains each of them and states that it accepts images. Requests ask OpenRouter
to use only hosts that do not keep or train on the data (``data_collection: deny``), unless the operator allows
it in the settings. The access key is read from the environment variable OPENROUTER_API_KEY or from the user
settings; it is never shown, logged or stored in a session.
"""
from __future__ import annotations

import json
import os
import time
from pathlib import Path

import httpx
import yaml

from ..usage import OUTSIDE
from .base import Options, ProviderError, Reply, short_error
from .openai_compatible import OpenAICompatibleProvider

BASE_URL = "https://openrouter.ai/api/v1"
EFFORT_ORDER = ("none", "minimal", "low", "medium", "high", "xhigh", "max")
PREFERENCE = {"low": ("low", "minimal", "medium", "high"),
              "high": ("high", "xhigh", "medium", "max", "low"),
              "max": ("max", "xhigh", "high", "medium")}


def recommended_ids() -> list[dict]:
    path = Path(__file__).with_name("openrouter_recommended.yaml")
    with open(path, encoding="utf-8") as fh:
        return list((yaml.safe_load(fh) or {}).get("models") or [])


def _price_per_million(value) -> float | None:
    try:
        return round(float(value) * 1e6, 4)
    except (TypeError, ValueError):
        return None


def describe_model(meta: dict) -> dict:
    """The facts about one model that the interface needs, from an entry of OpenRouter's model list."""
    arch = meta.get("architecture") or {}
    pricing = meta.get("pricing") or {}
    reasoning = meta.get("reasoning")
    params = meta.get("supported_parameters") or []
    efforts = [e for e in (reasoning or {}).get("supported_efforts") or [] if e in EFFORT_ORDER]
    return {
        "id": meta.get("id"),
        "name": meta.get("name") or meta.get("id"),
        "vision": "image" in (arch.get("input_modalities") or []),
        "price_input_per_million": _price_per_million(pricing.get("prompt")),
        "price_output_per_million": _price_per_million(pricing.get("completion")),
        "context": meta.get("context_length"),
        "thinks": reasoning is not None or "reasoning" in params,
        "thinking_mandatory": bool((reasoning or {}).get("mandatory")),
        "efforts": sorted(efforts, key=EFFORT_ORDER.index),
        "default_effort": (reasoning or {}).get("default_effort"),
        "structured_outputs": "structured_outputs" in params,
        "json_mode": "response_format" in params,
        "open_weight": meta.get("is_open_weight"),
    }


def map_thinking(model: dict | None, level: str) -> tuple[dict | None, str, str]:
    """Translate a thinking level into OpenRouter's ``reasoning`` field for one model.

    Returns the field (None to leave it out), the level actually used, and a note when the level had to be
    changed because the model does not support it.
    """
    if not model or not model.get("thinks"):
        return None, "off", ("" if level == "off" else "This model does not think before answering; the thinking "
                             "level has no effect.")
    efforts = [e for e in model.get("efforts") or [] if e != "none"]
    mandatory = model.get("thinking_mandatory")
    if level == "off":
        if not mandatory:
            return {"enabled": False}, "off", ""
        lowest = efforts[0] if efforts else None
        if lowest:
            return {"effort": lowest}, lowest, (f"This model always thinks; its lowest level, {lowest}, was used.")
        return None, "default", "This model always thinks; its default level was used."
    if not efforts:
        return {"enabled": True}, "on", ("This model offers no thinking levels; thinking was switched on.")
    for candidate in PREFERENCE[level]:
        if candidate in efforts:
            note = "" if candidate == level else (f"This model does not offer the level {level}; {candidate} was used.")
            return {"effort": candidate}, candidate, note
    return {"effort": efforts[-1]}, efforts[-1], ""


class OpenRouterProvider(OpenAICompatibleProvider):
    name = "openrouter"
    label = "OpenRouter (hosted models on the internet)"

    def __init__(self, settings: dict | None = None, config_dir: Path | None = None):
        settings = dict(settings or {})
        settings["url"] = BASE_URL
        super().__init__(settings)
        self.config_dir = Path(config_dir) if config_dir else None

    def location(self) -> str:
        return OUTSIDE

    def destination(self) -> str:
        from .openai_compatible import origin
        return origin(BASE_URL)

    def parallel(self) -> int:
        return int(self.settings.get("parallel") or 4)

    def api_key(self) -> str:
        return os.environ.get("OPENROUTER_API_KEY") or str(self.settings.get("api_key") or "")

    def key_source(self) -> str:
        if os.environ.get("OPENROUTER_API_KEY"):
            return "environment"
        return "settings" if self.settings.get("api_key") else ""

    def headers(self) -> dict:
        key = self.api_key()
        if not key:
            raise ProviderError("No OpenRouter access key is set. Set the environment variable OPENROUTER_API_KEY "
                                "or enter the key in the Assistant settings.", "no_key")
        return {"Content-Type": "application/json", "Authorization": f"Bearer {key}"}

    # ---- model list -----------------------------------------------------------------------------------------
    def _cache_path(self) -> Path | None:
        return self.config_dir / "cache" / "openrouter_models.json" if self.config_dir else None

    def raw_models(self, refresh: bool = False) -> list[dict]:
        path = self._cache_path()
        if path and path.exists() and not refresh:
            try:
                cached = json.loads(path.read_text(encoding="utf-8"))
                return cached["data"]
            except (ValueError, KeyError, OSError):
                pass
        self.confirm_models(refresh)
        try:
            r = httpx.get(f"{BASE_URL}/models", timeout=20.0)
            r.raise_for_status()
            data = r.json()["data"]
        except (httpx.HTTPError, ValueError, KeyError) as exc:
            if path and path.exists():
                try:
                    return json.loads(path.read_text(encoding="utf-8"))["data"]
                except (ValueError, KeyError, OSError):
                    pass
            raise ProviderError("The OpenRouter model list could not be read. Check the internet connection.",
                                "unreachable", short_error(exc)) from None
        if path:
            try:
                path.parent.mkdir(parents=True, exist_ok=True)
                tmp = path.with_suffix(".tmp")
                tmp.write_text(json.dumps({"fetched": time.time(), "data": data}), encoding="utf-8")
                tmp.replace(path)
            except OSError:
                pass
        return data

    def models(self, refresh: bool = False) -> list[dict]:
        described = {m.get("id"): describe_model(m) for m in self.raw_models(refresh)}
        out, seen = [], set()
        for entry in recommended_ids():
            d = described.get(entry["id"])
            if d and d["vision"]:
                out.append({**d, "recommended": True, "note": entry.get("note", "")})
                seen.add(d["id"])
        rest = sorted((d for i, d in described.items() if d["vision"] and i not in seen), key=lambda d: d["name"])
        out.extend({**d, "recommended": False, "note": ""} for d in rest)
        return out

    def model_info(self, model_id: str) -> dict | None:
        try:
            for m in self.raw_models():
                if m.get("id") == model_id:
                    return describe_model(m)
        except ProviderError:
            return None
        return None

    def _model_ids(self, refresh: bool = False) -> list[str]:
        return [m["id"] for m in self.models(refresh)]

    def resolve_model(self, model: str | None) -> str:
        model = model or self.settings.get("model") or "auto"
        if model == "auto":
            rec = [m for m in self.models() if m.get("recommended")]
            if not rec:
                raise ProviderError("None of the recommended models is available on OpenRouter; choose a model.",
                                    "bad_request")
            return rec[0]["id"]
        return model

    def status(self) -> dict:
        base = {"provider": self.name, "label": self.label, "location": OUTSIDE}
        if not self.api_key():
            return {**base, "ready": False, "message": "No OpenRouter access key is set. Set the environment "
                    "variable OPENROUTER_API_KEY or enter the key in the settings."}
        try:
            n = len(self.models())
        except ProviderError as exc:
            if exc.kind == "need_models":
                return {**base, "ready": True, "message": "Choose Load models to review the model list request.",
                        "key": self.key_source()}
            return {**base, "ready": False, "message": exc.message, "key": self.key_source()}
        return {**base, "ready": True, "key": self.key_source(),
                "message": f"An access key is set (from the {self.key_source()}); {n} models that read images "
                           "are available."}

    def thinking_levels(self, model: str | None = None) -> dict:
        info = self.model_info(model or self.resolve_model(None))
        return {level: map_thinking(info, level)[1] for level in ("off", "low", "high", "max")}

    # ---- request ----------------------------------------------------------------------------------------------
    def thinking_fields(self, model: str, level: str) -> tuple[dict, str]:
        info = self.model_info(model)
        field, used, note = map_thinking(info, level)
        self._thinking_note = note
        return ({"reasoning": field} if field is not None else {}), used

    def initial_format(self, model: str, schema: dict | None) -> str:
        if schema is None:
            return "text"
        remembered = self._format_memory.get((self.base_url, model))
        if remembered:
            return remembered
        info = self.model_info(model) or {}
        if info.get("structured_outputs"):
            return "json_schema"
        return "json_object" if info.get("json_mode") else "text"

    def extra_fields(self, model: str) -> dict:
        allow = str(self.settings.get("data_collection") or "deny") == "allow"
        return {"provider": {"data_collection": "allow" if allow else "deny", "require_parameters": True},
                "usage": {"include": True}}

    def _capability_refusal(self, r: httpx.Response) -> bool:
        return r.status_code == 404 and "endpoint" in r.text.lower()

    def _raise_for_status(self, r: httpx.Response, model: str) -> None:
        if r.status_code == 404 and "endpoint" in r.text.lower():
            raise ProviderError("No host of this model on OpenRouter accepts the request with the current privacy "
                                "setting (no data collection). Choose another model, or allow data collection "
                                "in the settings.", "refused", short_error(r.text))
        super()._raise_for_status(r, model)

    def _complete(self, messages, schema, options: Options) -> Reply:
        self._thinking_note = ""
        reply = super()._complete(messages, schema, options)
        if self._thinking_note:
            reply.notes.insert(0, self._thinking_note)
        return reply
