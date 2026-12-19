"""Small desktop-only changes to the staged copy. Never change the input tree."""


def provider(name, content):
    """No pre-filled service address. Keep the vendor-specific credential bound to that vendor."""
    def change(old, new):
        nonlocal text
        if text.count(old) != 1:
            raise RuntimeError(f'Review desktop adapter for updated {name}: {old[:45]}')
        text = text.replace(old, new)

    if name == 'assistant/providers/openrouter.py':
        text = content.decode()
        change('BASE_URL = "https://openrouter.ai/api/v1"', '''def configured_url(settings):
    from urllib.parse import urlsplit
    value = str(settings.get("url") or "").strip().rstrip("/")
    if not value:
        return ""
    try:
        parsed = urlsplit(value)
        if (parsed.scheme == "https" and parsed.netloc == "openrouter.ai"
                and parsed.path == "/api/v1" and not parsed.query and not parsed.fragment
                and parsed.geturl() == value):
            return value
    except ValueError:
        pass
    raise ProviderError("Enter the official OpenRouter HTTPS API base address.", "bad_request")

''')
        change('settings["url"] = BASE_URL', 'settings["url"] = configured_url(settings)')
        change('return origin(BASE_URL)', 'return origin(self.base_url)')
        change('path = self._cache_path()', '''if not self.base_url:
            raise ProviderError("Enter the OpenRouter API address in Settings.", "bad_request")
        path = self._cache_path()''')
        change('f"{BASE_URL}/models"', 'f"{self.base_url}/models"')
        change('if not self.api_key():', '''if not self.base_url:
            return {**base, "ready": False, "message": "Enter the OpenRouter API address in Settings."}
        if not self.api_key():''')
        change('key = self.api_key()', '''if not self.base_url:
            raise ProviderError("Enter the OpenRouter API address in Settings.", "bad_request")
        key = self.api_key()''')
        compile(text, name, 'exec')
        return text.encode()
    if name == 'web/js/views/assistant.js':
        text = content.decode()
        change('const [url, setUrl] = useState(s.openai_compatible?.url || "");',
               '''const [url, setUrl] = useState(s.openai_compatible?.url || "");
  const [routerURL, setRouterURL] = useState(s.openrouter?.url || "");''')
        change('const reachable = prov !== "openai_compatible" || !!url.trim();',
               '''const reachable = prov === "openrouter" ? !!routerURL.trim() : prov !== "openai_compatible" || !!url.trim();''')
        change('const savedAddress = prov !== "openai_compatible" || !!(s.openai_compatible?.url || "").trim();',
               '''const savedAddress = !["openai_compatible", "openrouter"].includes(prov) || !!(s[prov]?.url || "").trim();''')
        change('[prov, savedAddress, s.openai_compatible?.url]', '[prov, savedAddress, s[prov]?.url]')
        change('...(prov === "openai_compatible" ? { url } : {})',
               '...(prov === "openai_compatible" ? { url } : prov === "openrouter" ? { url: routerURL } : {})')
        field = '${prov === "openai_compatible" ? html`<label>${T.assist.address}'
        change(field, '''${prov === "openrouter" ? html`<label>OpenRouter API address<input class="field mono" value=${routerURL} onInput=${(e) => setRouterURL(e.target.value)} placeholder="Paste the official API base address" /></label>` : null}
    ''' + field)
        return text.encode()
    return content
