#!/usr/bin/env bash
# Start LegendPlex Analyzer on Linux, macOS or Windows Subsystem for Linux.
#
# On first use this script creates a Python environment outside the application folder
# (~/.venvs/legendplex-analyzer, or the folder named in LEGENDPLEX_ANALYZER_VENV) and installs the packages
# listed in pyproject.toml. Later starts reuse that environment. Arguments are passed to the application,
# for example:  ./run.sh --port 8800 --no-browser
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
export PYTHONDONTWRITEBYTECODE=1 OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 MKL_NUM_THREADS=1
VENV="${LEGENDPLEX_ANALYZER_VENV:-$HOME/.venvs/legendplex-analyzer}"

python_ok() {
    "$1" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)' >/dev/null 2>&1
}

PY=""
for candidate in python3.13 python3.12 python3.11 python3.10 python3 python; do
    if command -v "$candidate" >/dev/null 2>&1 && python_ok "$candidate"; then
        PY="$(command -v "$candidate")"
        break
    fi
done

if [ -z "$PY" ]; then
    if [ -x "$VENV/bin/python" ] && python_ok "$VENV/bin/python"; then
        PY="$VENV/bin/python"
    else
        found=""
        for candidate in python3 python; do
            if command -v "$candidate" >/dev/null 2>&1; then
                found="$("$candidate" -c 'import sys; print(sys.version.split()[0])' 2>/dev/null || true)"
                break
            fi
        done
        if [ -n "$found" ]; then
            echo "LegendPlex Analyzer needs Python 3.10 or later, but the newest Python found is $found." >&2
        else
            echo "LegendPlex Analyzer needs Python 3.10 or later, and no Python was found on this computer." >&2
        fi
        echo "Install Python from https://www.python.org (on Ubuntu: sudo apt install python3 python3-venv) and start again." >&2
        exit 1
    fi
fi

VENV_PY="$("$PY" "$HERE/legendplex_analyzer/server/bootstrap.py" --venv "$VENV" | tail -n 1)"
if [ -z "$VENV_PY" ] || [ ! -x "$VENV_PY" ]; then
    echo "The Python environment of LegendPlex Analyzer could not be prepared; see the messages above." >&2
    exit 1
fi

export PYTHONPATH="$HERE${PYTHONPATH:+:$PYTHONPATH}"
exec "$VENV_PY" -m legendplex_analyzer "$@"
