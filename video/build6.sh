#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
export PATH=/usr/local/bin:/usr/bin:/bin
export PYTHONDONTWRITEBYTECODE=1 PYTHONNOUSERSITE=1 OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 MKL_NUM_THREADS=1
py=${PYTHON:-python3}
export HOME="$PWD/run/v6" TMPDIR="$PWD/run/v6/tmp" XDG_CACHE_HOME="$PWD/run/v6/cache"
mkdir -p "$TMPDIR" "$XDG_CACHE_HOME" work/v6/{logs,media,frames,review}
unset V5_BATCH PYTHONPATH
(cd out/previous-2 && sha256sum -c checksums.sha256)
case "${1:-all}" in
  audio|render|copies|mux|captions) "$py" -u build6.py "$1" ;;
  all) "$py" -u build6.py all && "$py" -u check6.py ;;
  check) "$py" -u check6.py ;;
  *) exit 2 ;;
esac
