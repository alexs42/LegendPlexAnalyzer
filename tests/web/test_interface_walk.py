"""Run the shared desktop walk against an unmodified local server."""
import os
from pathlib import Path
import sys

import pytest

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture
def walk(tmp_path):
    pw = pytest.importorskip("playwright.sync_api", reason="Install Playwright and its Chromium to run the interface walk")
    from interface_walk import Walk, server

    home = tmp_path / "test home"
    (home / "Žluťoučký test").mkdir(parents=True)
    search_path = os.pathsep.join(filter(None, (str(ROOT), os.getenv("PYTHONPATH"))))
    env = dict(os.environ, HOME=str(home), USERPROFILE=str(home), PYTHONPATH=search_path,
               LEGENDPLEX_ANALYZER_CONFIG=str(home / "settings"),
               LEGENDPLEX_ANALYZER_SESSIONS=str(home / "test sessions"))
    env.pop("OPENROUTER_API_KEY", None)
    with pw.sync_playwright() as engine:
        chrome = Path(engine.chromium.executable_path)
        if not chrome.is_file():
            cache = Path(os.environ.get("PLAYWRIGHT_BROWSERS_PATH", Path.home() / ".cache/ms-playwright"))
            chrome = max(cache.glob("chromium-*/chrome-linux*/chrome"), default=None)
            if not chrome:
                chrome = max(cache.glob("chromium_headless_shell-*/**/chrome-headless-shell"), default=None)
            if not chrome:
                pytest.skip("Playwright Chromium unavailable. Run playwright install chromium to enable the interface walk.")
        browser = engine.chromium.launch(executable_path=str(chrome), headless=True)
        try:
            with server(sys.executable, ROOT, tmp_path, env) as url:
                w = Walk(browser, tmp_path)
                try:
                    w.start(url)
                    yield w, home, env
                finally:
                    w.close()
        finally:
            browser.close()


def test_interface_walk(walk, demo_folder):
    from interface_walk import browse, demonstration
    w, home, _ = walk
    browse(w, home)
    demonstration(w, demo_folder[0])


def test_review_outside(walk, demo_folder):
    from assistant_ui import review_outside
    w, _, env = walk
    w.open(demo_folder[0])
    review_outside(w, env)


def test_assistant_setup(walk, tmp_path):
    from legendplex_analyzer.engine import simulate
    from assistant_ui import scripted_setup

    w, _, env = walk
    folder = tmp_path / "single kit"
    simulate.make_plate(simulate.SINGLE_DESIGN, folder=folder)
    for extra in ("panel.yaml", "layout.csv"):
        (folder / extra).unlink()
    w.open(folder)
    scripted_setup(w, env)


def test_assistant_suggestions(walk):
    from assistant_ui import suggestions
    w, _, env = walk
    w.open()
    suggestions(w, env)


def test_drop_reopen_and_delete(walk, demo_folder):
    from interface_walk import drop_and_reopen
    w, _, env = walk
    drop_and_reopen(w, demo_folder[0], env)
