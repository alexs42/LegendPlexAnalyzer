"""Entry point for the isolated Windows desktop tests. Run from the rig root."""
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import json
from zipfile import ZipFile
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import time
import traceback

TESTS = Path(__file__).resolve().parent
ROOT = TESTS.parent
APP = ROOT / "LegendPlex Analyzer"
DESKTOP = APP / "desktop"
PYTHON = APP / "runtime/python.exe"
OUT = ROOT / "out"
OUT.mkdir(exist_ok=True)
sys.path.insert(0, str(ROOT / "pw"))


def isolated(name):
    home = OUT / name / time.strftime("%m%d_%H%M%S") / "test home"
    home.mkdir(parents=True)
    env = dict(os.environ, OMP_NUM_THREADS="1", OPENBLAS_NUM_THREADS="1", MKL_NUM_THREADS="1",
               PYTHONPATH=str(DESKTOP), PYTHONDONTWRITEBYTECODE="1", PYTHONNOUSERSITE="1")
    for key in ("OPENROUTER_API_KEY", "PYTHONHOME", "BROWSER"):
        env.pop(key, None)
    for key, rel in dict(TEMP="temp", TMP="temp", USERPROFILE=".", HOME=".", LOCALAPPDATA="local",
                         APPDATA="roaming", MPLCONFIGDIR="mpl", LEGENDPLEX_ANALYZER_CONFIG="test config",
                         LEGENDPLEX_ANALYZER_SESSIONS="test sessions").items():
        path = home / rel
        path.mkdir(exist_ok=True)
        env[key] = str(path)
    env["PATH"] = os.pathsep.join((str(APP / "runtime"), str(Path(os.environ["SystemRoot"]) / "System32")))
    return env


def desktop(out, env):
    state = Path(env["LOCALAPPDATA"]) / "legendplex-analyzer"
    result = subprocess.run([APP / "LegendPlex Analyzer.exe", "--selftest"], cwd=APP, env=env, timeout=600)
    report = (state / "selftest.txt").read_text(encoding="utf-8")
    print(report)
    assert result.returncode == 0 and report.strip().endswith("PASS")
    assert "Verified 94 resources" in report and "model check" in report and "Read bundled design PDF" in report
    return {"selftest": report}


def controls(out, env):
    result = subprocess.run([PYTHON, "-I", "-B", "-X", "utf8", TESTS / "test_launcher.py", DESKTOP],
                            cwd=ROOT, env=env, timeout=300, capture_output=True, encoding="utf-8")
    print(result.stdout, result.stderr)
    assert result.returncode == 0 and "Tk buttons" in result.stdout, result.stdout + result.stderr
    return {"controls": result.stdout}


def units(out, env):
    dest = Path(env["USERPROFILE"])
    with ZipFile(TESTS / "units.zip") as archive:
        archive.extractall(dest)
    env.update(PYTHONPATH=os.pathsep.join([str(DESKTOP), str(dest / "lib")]), PYTEST_DISABLE_PLUGIN_AUTOLOAD="1")
    shutil.copytree(DESKTOP / "legendplex_analyzer/web", dest / "legendplex_analyzer/web")
    # Keep the application imported from the desktop, including in tests which spawn Python.
    env.update(PYTHONUTF8="1", PYTHONPATH=os.pathsep.join([env["PYTHONPATH"], str(dest / "cases")]))
    base = [PYTHON, "-B", "-X", "utf8", "-m", "pytest", "-p", "no:cacheprovider", "-q", "-ra", "--tb=short"]
    collected = subprocess.run([*base, "--collect-only", "cases"], cwd=dest, env=env, timeout=240,
                               capture_output=True, encoding="utf-8")
    (out / "collected.log").write_text(collected.stdout + collected.stderr, encoding="utf-8")
    collected.check_returncode()
    tests = [line for line in collected.stdout.splitlines() if line.startswith("cases/") and "::" in line]
    assert tests and len(set(tests)) == len(tests) == int(re.search(r"(\d+) tests collected", collected.stdout)[1])
    # Split long generated histories and conversations. Keep other module fixtures together.
    tests_by_module = Counter(test.split("::")[0] for test in tests)
    groups = {}
    for test in tests:
        module, case = test.split("::", 1)
        key = test if case.startswith(("test_generated_histories[", "test_generated_conversations[")) else module
        groups.setdefault(key, []).append(test)
    first = ("outside_safety", "pending_safety", "engine_release", "generated_", "engine_warnings", "server_routes")
    jobs = sorted(groups, key=lambda k: next((i for i, x in enumerate(first) if x in k), len(first)))
    print("Collected", len(tests), "non-browser tests", flush=True)

    def run(job):
        i, key = job
        home = dest / str(i)
        home.mkdir()
        sub = dict(env, LEGENDPLEX_ANALYZER_CONFIG=str(home / "config"),
                   LEGENDPLEX_ANALYZER_SESSIONS=str(home / "sessions"), MPLCONFIGDIR=str(home / "mpl"))
        # A partial module must run just its selected cases, without repeating the split cases.
        args = [key] if len(groups[key]) == tests_by_module[key] else groups[key]
        with (home / "pytest.log").open("w", encoding="utf-8") as f:
            proc = subprocess.run([*base, "--basetemp", home / "tmp", *args], cwd=dest, env=sub, timeout=2000,
                                  stdout=f, stderr=subprocess.STDOUT)
        text = (home / "pytest.log").read_text(encoding="utf-8", errors="replace").strip()
        tail = text.splitlines()[-1] if text else "No result"
        count = re.search(r"(\d+) passed", tail)
        passed = int(count[1]) if count else 0
        print(i, key, tail, flush=True)
        return proc.returncode == 0 and passed == len(groups[key]), passed, key + "\n" + text

    with ThreadPoolExecutor(max_workers=7) as pool:
        results = list(pool.map(run, enumerate(jobs)))
    summary = f"{sum(row[1] for row in results)}/{len(tests)} passed"
    (out / "pytest.log").write_text("\n".join([row[2] for row in results] + [summary]), encoding="utf-8")
    print(summary)
    assert all(row[0] for row in results), summary
    return {"pytest": summary}


def browser_case(task):
    def run(out, env):
        from playwright.sync_api import sync_playwright
        from interface_walk import Walk, server
        with server(PYTHON, ROOT, out, env) as address, sync_playwright() as pw:
            browser = pw.chromium.launch(channel="msedge", headless=True)
            try:
                w = Walk(browser, out)
                try:
                    w.start(address)
                    result = task(w, ROOT, env) or {}
                    return dict(result, actions=len(w.actions), downloads=w.saved, errors=w.errors)
                finally:
                    w.close()
            finally:
                browser.close()
    return run


def folders(out, env):
    from start_walk import folders as first, reopen
    initial = browser_case(first)(out, env)
    restart = out / "restart"
    restart.mkdir(exist_ok=True)
    again = browser_case(reopen)(restart, env)
    assert again["reopened"] in initial["opened"]
    initial["reopened"] = again["reopened"]
    initial["actions"] += again["actions"]
    return initial


def main():
    for key in ("TMP", "TEMP"):
        os.environ[key] = str(OUT)
    from assistant_walk import model, conversation, outside, suggestions, scripted
    from start_walk import walk
    from document_walk import readers, local_tables, refusals, document_preview, documents
    cases = dict(walk=browser_case(walk), folders=folders, desktop=desktop, controls=controls, units=units,
                 outside=browser_case(outside), suggestions=browser_case(suggestions), scripted=browser_case(scripted),
                 readers=readers, tables=browser_case(local_tables), refusals=browser_case(refusals),
                 document_preview=browser_case(document_preview), documents=browser_case(documents),
                 conversation=browser_case(conversation), model=browser_case(model))
    selection = TESTS / "select.txt"
    names = selection.read_text(encoding="utf-8-sig").split() if selection.exists() else list(cases)
    assert len(names) == len(set(names)) and all(n in cases for n in names)
    print("Build", (APP / "VERSION.txt").read_text().strip(), "cases", names)

    def execute(name):
        sys.stdout.write(f"Starting {name} {time.strftime('%H:%M:%S')}\n")
        try:
            result = cases[name](OUT / name, isolated(name))
        except Exception:
            traceback.print_exc()
            result = {"error": traceback.format_exc()}
        status = "FAIL" if "error" in result else "PASS"
        sys.stdout.write(f"{name} {status} {time.strftime('%H:%M:%S')}\n")
        (OUT / (name + ".json")).write_text(json.dumps(result, indent=2), encoding="utf-8")
        return result

    # Each thread owns its Playwright instance, server, config, sessions and output.
    live = {"model", "conversation", "documents"}
    with ThreadPoolExecutor(max_workers=4) as pool:
        jobs = [pool.submit(execute, n) for n in names if n not in live]
        results = [execute(n) for n in names if n in live]
        results.extend(job.result() for job in jobs)
    code = int(not results or any("error" in row for row in results))
    summary = {"build": (APP / "VERSION.txt").read_text().strip(), "cases": names, "exit": code}
    if not code:
        traces = [OUT / n / "walk.json" for n in names if n not in {"units", "desktop", "controls", "readers"}]
        if "folders" in names:
            traces.append(OUT / "folders/restart/walk.json")
        walks = [json.loads(p.read_text(encoding="utf-8")) for p in traces]
        summary.update(actions=sum(len(w["actions"]) for w in walks),
                       controls=len({label for w in walks for label in w["controls"]}),
                       downloads=sum(len(w["downloads"]) for w in walks),
                       browser_errors=sum(len(w["errors"]) for w in walks))
    (OUT / "summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print("Runner exit", code)
    return code


if __name__ == "__main__":
    sys.exit(main())
