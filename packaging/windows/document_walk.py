"""Drive the packaged server and compare its reader output to the Linux originals."""
import json
from pathlib import Path
import subprocess

from assistant_ui import settings
from assistant_walk import HOST, fcs_only
from design_walk import invalid, mixed, outside, tables


def readers(out, env):
    root = Path(__file__).resolve().parents[1]
    interpreter = root / "LegendPlex Analyzer/runtime/python.exe"
    folder = root / "documents"
    result = out / "windows.json"
    subprocess.run([interpreter, "-B", "-X", "utf8", root / "tests/design_files.py", folder, result],
                   env=env, cwd=root, check=True, timeout=180)
    linux = json.loads((folder / "linux.json").read_text(encoding="utf-8"))
    windows = json.loads(result.read_text(encoding="utf-8"))
    assert linux.keys() == windows.keys()
    for name, doc in linux.items():
        assert windows[name] == doc, (name, windows[name], doc)
    return {"matched": list(windows)}


def local_tables(w, root, env):
    fcs_only(w, root, env)
    return tables(w, root / "documents")


def refusals(w, root, env):
    w.open(root / "plates/single kit")
    return invalid(w, root / "documents")


def document_preview(w, root, env):
    fcs_only(w, root, env)
    return outside(w, env, root / "documents")


def documents(w, root, env):
    fcs_only(w, root, env)
    settings(w, HOST)
    with w.p.expect_response(lambda r: r.request.method == "PUT" and r.url.endswith("/assistant/config")):
        w.button("Save and switch on")
    w.button("Back to the answers")
    return mixed(w, root / "documents")
