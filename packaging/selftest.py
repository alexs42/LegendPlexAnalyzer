"""Run with the desktop executable's --selftest option. No browser or real user data."""
import hashlib
import json
import importlib
import importlib.metadata
import logging
import math
import os
from pathlib import Path
import platform
import sys
import tempfile

from launcher import LocalServer

# Fixed snap17 Linux reference, measured through /api/sessions/{id}/analysis.
# These are dilution-adjusted concentrations for three quantifiable well/bead pairs.
EXPECTED = {("A3", "B6"): 1651.92620136, ("C6", "B4"): 4451.80525370, ("G11", "B2"): 384.21730096}
MODULES = {"scikit-learn": "sklearn", "python-dateutil": "dateutil", "pillow": "PIL", "pyyaml": "yaml",
           "fonttools": "fontTools", "opentelemetry-api": "opentelemetry.trace"}


def check_imports():
    import tkinter as tk
    if sys.platform in ("win32", "darwin"):
        root = tk.Tk()
        root.withdraw()
        root.update_idletasks()
        root.destroy()
    else:
        tk.Tcl()
    imports = []
    for dist in importlib.metadata.distributions():
        name = dist.metadata["Name"].lower().replace("_", "-")
        importlib.import_module(MODULES.get(name, name.replace("-", "_")))
        imports.append(name)
    for mod in ("numpy.linalg", "scipy.optimize", "sklearn.mixture", "PIL.Image", "matplotlib.backends.backend_agg",
                "legendplex_analyzer.export.figures", "legendplex_analyzer.export.workbook",
                "legendplex_analyzer.assistant.settings", "legendplex_analyzer.server.app"):
        importlib.import_module(mod)
    from legendplex_analyzer.assistant import settings
    if settings.load()["enabled"]:
        raise RuntimeError("The Assistant must be off by default")
    return imports


def check_resources(lines):
    from PIL import Image
    from matplotlib.ft2font import FT2Font
    from legendplex_analyzer.assistant import tasks, redact
    from legendplex_analyzer.assistant.providers.openrouter import recommended_ids
    from legendplex_analyzer.engine.panels import read_panel

    desktop = Path(__file__).resolve().parent
    resources = json.loads((desktop / "resources.json").read_text(encoding="utf-8"))
    if not {"assistant/prompts/documents.md", "web/js/views/documents.js"} <= resources.keys():
        raise ValueError("Missing design document resources")
    for rel, digest in resources.items():
        path = desktop / "legendplex_analyzer" / rel
        data = path.read_bytes()
        if not data or hashlib.sha256(data).hexdigest() != digest:
            raise ValueError(f"Missing or damaged resource: {rel}")
        if rel.startswith("panels/"):
            read_panel(path)
        elif rel.startswith("assistant/prompts/"):
            if not tasks.prompt_text(path.stem).strip():
                raise ValueError(f"Empty prompt: {rel}")
        elif path.suffix == ".ttf":
            FT2Font(str(path))
        elif path.suffix in (".png", ".webp"):
            with Image.open(path) as image:
                image.load()
    with Image.open(desktop / "mark.png") as image:
        image.load()
    if not recommended_ids() or not redact._vocabulary()[0] or not redact.library_panel_names():
        raise ValueError("Empty Assistant data")
    lines.append(f"Verified {len(resources)} resources including prompts, vocabulary, panels, fonts and images.")


def check_assistant(lines):
    from legendplex_analyzer.assistant import check, settings, tasks
    from legendplex_analyzer.assistant.providers.base import Options, Provider, Reply

    class Stub(Provider):
        name = "openai_compatible"
        calls = 0
        pictures = 0

        def location(self):
            return "network"

        def _complete(self, messages, schema, options):
            self.calls += 1
            self.pictures += sum(p["type"] == "image" for m in messages for p in m["content"])
            answer = {"answer": "Inspect the gates.", "findings": [], "proposals": [], "requests": []}
            return Reply(answer, json.dumps(answer), {}, 0.01, "stub")

    stub = Stub()
    case = check.gate_case("test", "Clean well", 1)
    result = tasks.run(check.CaseHandle(case), "chat", {"message": "How do I inspect the gates?"},
                       stub, settings.load())
    if not result["valid"] or stub.calls != 1 or not result["answer"]["text"]:
        raise ValueError("Assistant turn failed")
    stub.pictures = 0
    result = check.run_check(stub, Options(), arms=("images",), cases=[case])
    if stub.calls != 2 or not stub.pictures or result["details"]["images"][0]["outcome"] != "clean":
        raise ValueError("Model check failed")
    lines.append(f"Assistant turn and one model check with {stub.pictures} plots passed using a stub.")


def check_demo(client, lines):
    answer = client.post("/api/sessions?wait=true", json={"source": "demo"})
    answer.raise_for_status()
    sid = answer.json()["id"]
    sample = Path(__file__).with_name("design-check.pdf")
    url = f"/api/sessions/{sid}/assistant/documents"
    upload = client.post(url, files={"file": (sample.name, sample.read_bytes(), "application/pdf")})
    upload.raise_for_status()
    doc, = upload.json()["documents"]
    reading = client.get(url + "/" + doc["id"])
    reading.raise_for_status()
    page, = reading.json()["pages"]
    if (page["text"].strip() != "Sample dilutions" or page["tables"] != [[["Well", "Dilution"], ["A3", "12"]]]
            or len(page["images"]) != 1):
        raise ValueError("Unexpected design document reading")
    import base64
    import io
    from PIL import Image
    with Image.open(io.BytesIO(base64.b64decode(page["images"][0], validate=True))) as image:
        image.load()
        if image.format != "PNG" or not image.convert("L").getextrema()[0] < 255:
            raise ValueError("Missing design page rendering")
    lines.append("Read bundled design PDF with text, a table and a rendered page.")
    response = client.get(f"/api/sessions/{sid}/analysis?complete=true")
    response.raise_for_status()
    data = response.json()
    if len(data["wells"]) != 96 or len(data["beads"]) != 13 or data["intervals_pending"]:
        raise ValueError("Incomplete demonstration plate")
    block = data["concentrations"]
    rows = [dict(zip(block["columns"], r, strict=True)) if isinstance(r, list) else r for r in block["rows"]]
    success = True
    for (well, bead), expected in EXPECTED.items():
        row, = [r for r in rows if r["well"] == well and r["bead"] == bead]
        value = row["adjusted"]
        ok = (row["status"] == "quantifiable" and isinstance(value, (int, float))
              and math.isclose(value, expected, rel_tol=0.001))
        lines.append(f"{well} {bead} adjusted {value} (expected {expected} ±0.1%) {'PASS' if ok else 'FAIL'}")
        success &= ok
    if not success:
        raise ValueError("A demonstration plate result changed")


def exercise(tmp, lines):
    os.environ["LEGENDPLEX_ANALYZER_CONFIG"] = str(tmp / "config")
    os.environ["LEGENDPLEX_ANALYZER_SESSIONS"] = str(tmp / "sessions")
    os.environ["MPLCONFIGDIR"] = str(tmp / "plots")
    os.environ.pop("OPENROUTER_API_KEY", None)
    names = check_imports()
    check_resources(lines)
    check_assistant(lines)
    lines.append(f"Imported {len(names)} distributions, Tk and application modules.")
    import httpx
    service = LocalServer(port=0, sessions=tmp / "sessions")
    service.start()
    try:
        service.wait_ready()
        base, code = service.address().split("/#code=")
        with httpx.Client(base_url=base, trust_env=False, timeout=600) as client:
            auth = client.post("/api/access", json={"code": code})
            auth.raise_for_status()
            if client.post("/api/access", json={"code": code}).status_code != 403:
                raise RuntimeError("Reused address accepted")
            client.headers.update({"X-LPA-Token": auth.json()["token"]})
            health = client.get("/api/health").json()
            if not health["ok"] or health["assistant_error"]:
                raise RuntimeError("The local application did not start correctly")
            check_demo(client, lines)
    finally:
        service.stop()
        service.join()
    if service.error:
        raise RuntimeError("Shutdown failed") from service.error


def run(folder):
    lines = [f"LegendPlex Analyzer   {sys.platform} {platform.machine()}   Python {platform.python_version()}"]
    code = 1
    try:
        with tempfile.TemporaryDirectory(prefix="LPA-check-") as temp:
            exercise(Path(temp), lines)
        code = 0
    except BaseException as exc:
        logging.exception("Self-test failed")
        lines.append(f"{type(exc).__name__}: {str(exc)[:240]} (see launcher.log)")
    lines.append("FAIL" if code else "PASS")
    (folder / "selftest.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return code
