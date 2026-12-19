#!/usr/bin/env bash
# Retake into a separate recording folder. Default render uses the delivered camera sources.
set -euo pipefail
cd "$(dirname "$0")"
source ./env.sh
case "${1:-render}" in
  capture)
    export TAKES="recordings/retake_$(date +%Y%m%d_%H%M%S)"
    mkdir -p "$TAKES"
    printf 'New camera folder is %s\n' "$TAKES"
    "$LPA" plates.py
    "$LPA" -u capture.py
    printf 'Inspect the actual answers in %s before conforming a new cut.\n' "$TAKES"
    ;;
  render)
    shift || true
    "$LPA" fonts.py
    "$LPA" score.py
    "$LPA" film.py render "$@"
    "$LPA" film.py join
    "$LPA" -u qa.py
    ;;
  review)
    "$LPA" -u qa.py
    ;;
  recordings)
    shift
    "$LPA" -u rushes.py "$@"
    ;;
  *) printf 'Use bash build.sh capture, recordings, render, or review.\n' >&2; exit 2;;
esac
