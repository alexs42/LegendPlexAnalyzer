"""Static checks of the browser interface: it loads nothing from the internet, every module it imports exists,
its vendored libraries and fonts carry their licences, and its texts follow the writing rules."""
from __future__ import annotations

import re
from pathlib import Path

WEB = Path(__file__).resolve().parents[2] / "legendplex_analyzer" / "web"
CODE = [p for p in WEB.rglob("*") if p.suffix in {".js", ".mjs", ".css", ".html"}]


def test_no_external_requests():
    """No script, style, font or request may point outside the application."""
    pattern = re.compile(r"""(?:src|href|url)\s*[=(]\s*["']?(?:https?:)?//""", re.I)
    fetches = re.compile(r"""fetch\(\s*["'`]https?://""", re.I)
    for p in CODE:
        text = p.read_text(encoding="utf-8")
        assert not pattern.search(text), f"{p.name} refers to an external address"
        assert not fetches.search(text), f"{p.name} fetches from an external address"


def test_module_imports_resolve():
    """Every relative import of every module names a file that exists (no build step, no package manager)."""
    imp = re.compile(r"""(?:import|export)\s*(?:[^'"`;]*?\sfrom\s*)?["'](\.{1,2}/[^"']+)["']""")
    for p in [q for q in CODE if q.suffix in {".js", ".mjs"}]:
        for target in imp.findall(p.read_text(encoding="utf-8")):
            assert (p.parent / target).resolve().is_file(), f"{p.relative_to(WEB)} imports missing {target}"


def test_index_loads_only_local_files():
    html = (WEB / "index.html").read_text(encoding="utf-8")
    for ref in re.findall(r"""(?:src|href)="([^"]+)\"""", html):
        if ref.startswith("data:"):
            continue
        assert (WEB / ref).is_file(), f"index.html refers to missing {ref}"
    assert "<script>" not in html, "inline scripts are refused by the content security policy"


def test_vendored_files_have_licences():
    vendor = {p.name for p in (WEB / "vendor").iterdir()}
    for lib in ("preact", "htm", "preact-signals", "preact-signals-core"):
        assert f"LICENSE-{lib}.txt" in vendor
    fonts = {p.name for p in (WEB / "fonts").iterdir()}
    assert any(n.startswith("OFL-") for n in fonts)
    assert sum(n.endswith(".woff2") for n in fonts) >= 2


def _interface_strings(source: str):
    """Yield literal text, including nested strings in template substitutions in lang.js."""
    # Track closing quotes and braces. A substitution contains code, which can itself
    # contain quoted alternatives or a nested template with user-visible punctuation.
    stack = []
    pos = start = 0
    while pos < len(source):
        end = stack[-1] if stack else None
        char = source[pos]
        if end in ('"', "'", "`"):
            if char == "\\":
                pos += 2
                continue
            if char == end:
                yield source[start:pos]
                stack.pop()
            elif end == "`" and source.startswith("${", pos):
                yield source[start:pos]
                stack.append("}")
                pos += 1
        elif source.startswith("//", pos):
            pos = source.find("\n", pos)
            if pos < 0:
                break
        elif source.startswith("/*", pos):
            pos = source.index("*/", pos + 2) + 1
        elif char in ('"', "'", "`"):
            stack.append(char)
            start = pos + 1
        elif end == "}" and char == "{":
            stack.append("}")
        elif end == "}" and char == "}":
            stack.pop()
            start = pos + 1
        pos += 1
    assert not stack, "Unclosed string or template substitution in the language file"


def test_nested_language_strings_distinguish_negation_from_punctuation():
    js = 'const f = p => `Use ${!p.bead ? "all!" : `curve ${p.bead}!`} here!`'
    assert list(_interface_strings(js)) == ["Use ", "all!", "curve ", "!", " here!"]


def test_interface_texts_follow_the_writing_rules():
    """No exclamation marks in interface text."""
    lang = (WEB / "js" / "lang.js").read_text(encoding="utf-8")
    for prose in _interface_strings(lang):
        assert "!" not in prose, f"exclamation mark in: {prose}"


def test_no_text_below_twelve_pixels():
    for p in [q for q in CODE if q.suffix == ".css"]:
        for size in re.findall(r"font-size:\s*(\d+(?:\.\d+)?)px", p.read_text(encoding="utf-8")):
            assert float(size) >= 12, f"{p.name} sets text of {size} px"
        for size in re.findall(r"--fs-\d:\s*(\d+)px", p.read_text(encoding="utf-8")):
            assert int(size) >= 12
