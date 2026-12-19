"""Location values and the disclosure derived from a session's Assistant records."""
from __future__ import annotations

from collections import Counter
from collections.abc import Mapping

NETWORK = "network"
OUTSIDE = "outside"
LOCATION_WORDS = {NETWORK: "stays on your network", OUTSIDE: "leaves this computer"}
SPREADSHEET = "spreadsheet"
PROVIDER_NAMES = {
    "openai_compatible": "OpenAI-compatible server",
    "openrouter": "OpenRouter",
    "codex_cli": "Codex command-line program",
    "claude_cli": "Claude Code command-line program",
}


def _requests(entry, parent=None):
    """Yield destinations once per send, including retries, never counting a plate and its parts twice."""
    parent = parent or {}
    provider = str(entry.get("provider") or parent.get("provider") or "unknown")
    if provider == SPREADSHEET:
        return
    coded = entry.get("coded", parent.get("coded"))
    locations = entry.get("request_locations")
    if isinstance(locations, list):
        for location in locations:
            yield location, provider, coded
        return
    # Saved exchanges without a send list have one reply per call, including repairs.
    parts = entry.get("parts")
    if isinstance(parts, Mapping):
        for part in parts.values():
            if isinstance(part, Mapping):
                yield from _requests(part, entry)
        return
    location = entry.get("location", parent.get("location"))
    replies = entry.get("replies")
    if entry.get("error") and not replies and not entry.get("sent"):
        return
    for _ in range(len(replies) if isinstance(replies, list) else 1):
        yield location, provider, coded


def has_model_request(entry) -> bool:
    return next(_requests(entry), None) is not None


def assistant_summary(log) -> dict:
    """A JSON-safe summary with the same wording for the report and the workbook."""
    outside = Counter()
    network = unknown = 0
    coded = True
    used = tables = False
    for entry in log or ():
        if not isinstance(entry, Mapping):
            continue
        if entry.get("provider") == SPREADSHEET:
            tables = True
            continue
        used = True
        for location, provider, names_coded in _requests(entry):
            if location == OUTSIDE:
                outside[provider] += 1
                # Outside requests always use codes. Respect an explicit contrary record.
                coded &= names_coded is not False
            elif location == NETWORK:
                network += 1
            else:
                unknown += 1

    n = sum(outside.values())
    sentences = []
    if n:
        requests = "1 request" if n == 1 else f"{n} requests"
        if len(outside) == 1:
            provider = next(iter(outside))
            kind = PROVIDER_NAMES.get(provider, provider)
            sentences.append(f"The Assistant sent {requests} to a provider outside your own network ({kind}).")
        else:
            kinds = [f"{PROVIDER_NAMES.get(p, p)} ({count})" for p, count in sorted(outside.items())]
            sentences.append(f"The Assistant sent {requests} to providers outside your own network.")
            sentences.append(f"The providers were {', '.join(kinds[:-1])} and {kinds[-1]}.")
        if coded:
            sentences.append("Sample and group names were replaced by codes.")
        else:
            sentences.append("Some of those requests were sent without replacing names by codes.")
    if unknown:
        sentences.append("The destination of some requests was not recorded.")
    elif network and not n:
        sentences.append("All requests stayed on this computer or your own network.")
    elif not n and used:
        sentences.append("No model requests were recorded.")
    elif not n and not tables:
        sentences.append("The Assistant (an optional language model) was not used in this analysis.")
    if tables:
        sentences.append("The application read tables on this computer without a model.")
    return {"requests": n + network + unknown, NETWORK: network, OUTSIDE: n, "unknown": unknown,
            "outside_providers": dict(sorted(outside.items())), "names_coded": coded if n else None,
            "text": " ".join(sentences)}
