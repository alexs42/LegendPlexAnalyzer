"""Prepare the Python environment of LegendPlex Analyzer (used by run.sh and run.bat).

This file is run directly by the start scripts with whatever Python they found, before any package of the
application can be imported, so it uses the standard library only.

It creates a virtual environment outside the application folder on first use (default
``~/.venvs/legendplex-analyzer``; on Windows ``%LOCALAPPDATA%\\legendplex-analyzer\\venv``), installs the
packages listed under ``[project] dependencies`` in ``pyproject.toml``, and installs them again whenever that list
changes. The application itself is not installed into the environment; the start scripts run it from its folder,
so that nothing is built or written inside the application folder. The last line written to standard output is the
path of the environment's Python interpreter; all messages go to standard error.
"""
from __future__ import annotations

import argparse
import hashlib
import os
import re
import subprocess
import sys
from pathlib import Path

MIN_VERSION = (3, 10)
HERE = Path(__file__).resolve().parent
PRODUCT = HERE.parent.parent


def say(text: str) -> None:
    print(text, file=sys.stderr, flush=True)


def default_venv() -> Path:
    if os.name == "nt":
        base = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
        return Path(base) / "legendplex-analyzer" / "venv"
    return Path.home() / ".venvs" / "legendplex-analyzer"


def venv_python(venv: Path) -> Path:
    return venv / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


def requirements(pyproject: Path) -> list[str]:
    """The entries of ``[project] dependencies`` in pyproject.toml."""
    text = pyproject.read_text(encoding="utf-8")
    try:
        import tomllib                                          # Python 3.11 and later
        return list(tomllib.loads(text).get("project", {}).get("dependencies", []))
    except ModuleNotFoundError:
        pass
    project = re.search(r"^\[project\]\s*$(.*?)(?=^\[|\Z)", text, re.S | re.M)
    if not project:
        return []
    m = re.search(r"^dependencies\s*=\s*\[(.*?)\]", project.group(1), re.S | re.M)
    if not m:
        return []
    return re.findall(r"""["']([^"']+)["']""", m.group(1))


def version_ok(python: Path | str) -> bool:
    try:
        out = subprocess.run([str(python), "-c", "import sys; print(sys.version_info >= %r)" % (MIN_VERSION,)],
                             capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.TimeoutExpired):
        return False
    return out.stdout.strip() == "True"


def ensure(venv: Path, pyproject: Path, quiet: bool = False) -> Path:
    py = venv_python(venv)
    if py.exists() and not version_ok(py):
        say(f"The environment in {venv} uses a Python older than {MIN_VERSION[0]}.{MIN_VERSION[1]}. Delete that "
            "folder and start again to create a new environment.")
        sys.exit(3)
    if not py.exists():
        say(f"Creating the Python environment of LegendPlex Analyzer in {venv} (only on first use).")
        venv.parent.mkdir(parents=True, exist_ok=True)
        r = subprocess.run([sys.executable, "-m", "venv", str(venv)], stdout=sys.stderr)
        if r.returncode != 0 or not py.exists():
            say("The Python environment could not be created. On Debian and Ubuntu, install the package "
                "python3-venv (sudo apt install python3-venv) and start again.")
            sys.exit(4)
    reqs = requirements(pyproject)
    stamp = hashlib.sha256("\n".join(sorted(reqs)).encode()).hexdigest()
    stamp_file = venv / ".legendplex-analyzer-requirements"
    current = stamp_file.read_text().strip() if stamp_file.exists() else ""
    if reqs and current != stamp:
        say("Installing the packages that LegendPlex Analyzer needs. This takes a few minutes on first use and "
            "needs an internet connection; later starts are immediate.")
        env = dict(os.environ, PIP_DISABLE_PIP_VERSION_CHECK="1", PYTHONDONTWRITEBYTECODE="1")
        q = ["-q"] if quiet else []
        r = subprocess.run([str(py), "-m", "pip", "install", *q, *reqs], env=env, stdout=sys.stderr)
        if r.returncode != 0:
            say("The packages could not be installed. Check the internet connection and start again; the messages "
                "above name the package that failed.")
            sys.exit(5)
        stamp_file.write_text(stamp + "\n")
    return py


def main(argv: list[str] | None = None) -> int:
    if sys.version_info < MIN_VERSION:
        say(f"LegendPlex Analyzer needs Python {MIN_VERSION[0]}.{MIN_VERSION[1]} or later; this is Python "
            f"{sys.version.split()[0]}. Install a newer Python from https://www.python.org and start again.")
        return 2
    ap = argparse.ArgumentParser(description="Prepare the Python environment of LegendPlex Analyzer.")
    ap.add_argument("--venv", default=os.environ.get("LEGENDPLEX_ANALYZER_VENV") or str(default_venv()))
    ap.add_argument("--pyproject", default=str(PRODUCT / "pyproject.toml"))
    ap.add_argument("--quiet", action="store_true")
    ap.add_argument("--check", action="store_true", help="only report what would be done")
    args = ap.parse_args(argv)
    venv, pyproject = Path(args.venv).expanduser(), Path(args.pyproject)
    if not pyproject.is_file():
        say(f"The file {pyproject} is missing; the application folder is incomplete.")
        return 6
    if args.check:
        say(f"Environment: {venv} ({'present' if venv_python(venv).exists() else 'to be created'}).")
        say("Packages: " + ", ".join(requirements(pyproject)))
        print(venv_python(venv))
        return 0
    print(ensure(venv, pyproject, args.quiet))
    return 0


if __name__ == "__main__":
    sys.exit(main())
