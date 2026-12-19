#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
case "${1:-final}" in
  capture)
    source ./env5.sh
    "$LPA" -u model_check.py
    if [ "$#" -eq 1 ]; then
      # Preserve the takes that went into the released film. A new batch is
      # selected explicitly so a failed pickup never changes a rebuild.
      export CAPTURE_SERIES=1
      batch="${V5_BATCH:-$(date +%Y%m%d_%H%M%S)}"
      [[ "$batch" =~ ^[a-zA-Z0-9_-]+$ ]] || exit 2
      prefix="v5_${batch}_"
      mkdir "work/v5/$batch"
      pids=()
      for scene in demo plate opening joint; do
        LPA_PORT=$((8812 + ${#pids[@]})) TAKE5="$prefix$scene" "$LPA" -u capture5.py "$scene" > "work/v5/$batch/$scene.log" 2>&1 &
        pids+=("$!")
      done
      status=0
      for pid in "${pids[@]}"; do wait "$pid" || status=1; done
      if [ "$status" -ne 0 ]; then exit "$status"; fi
      LPA_PORT=8818 RESUME23="${prefix}joint" TAKE5="${prefix}decision" "$LPA" -u capture5.py curves >"work/v5/$batch/decision.log" 2>&1
      printf 'Review the new takes with V5_BATCH=%s bash build.sh proof\n' "$batch"
    else
      exec "$LPA" -u capture5.py "$2"
    fi ;;
  final|proof|check|copies|mix|render)
    source ./env5.sh
    exec "$LPA" -u build5.py "$@" ;;
  *) exec bash build_previous.sh "$@" ;;
esac
