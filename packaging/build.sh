#!/usr/bin/env bash
set -euo pipefail
if [[ $# != 2 ]]; then
    echo "Usage: packaging/build.sh <application folder> <version label>" >&2
    exit 2
fi
export PATH=/usr/local/bin:/usr/bin:/bin
app=$(realpath -e -- "$1")
cd -- "$(dirname -- "${BASH_SOURCE[0]}")"
mkdir -p .tmp .cache
export TMPDIR="$PWD/.tmp" HOME="$PWD/.tmp" XDG_CACHE_HOME="$PWD/.cache"
export ZIG_GLOBAL_CACHE_DIR="$PWD/.cache/zig-cache" ZIG_LOCAL_CACHE_DIR="$PWD/.tmp/zig-cache"
export PIP_CONFIG_FILE=/dev/null PYTHONDONTWRITEBYTECODE=1 SOURCE_DATE_EPOCH=1704067200
unset PYTHONHOME PYTHONPATH VIRTUAL_ENV LEGENDPLEX_ANALYZER_CONFIG LEGENDPLEX_ANALYZER_SESSIONS
unset OPENROUTER_API_KEY BROWSER
python3 -I -B test_resources.py
exec python3 -I -B build.py "$app" "$2"
