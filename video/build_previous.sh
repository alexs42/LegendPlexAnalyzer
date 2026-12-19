#!/usr/bin/env bash
# Offline third cut. Original build recipes are build_first.sh and build_second.sh.
set -euo pipefail
cd "$(dirname "$0")"
source ./env3.sh
case "${1:-silent}" in
    render|silent) exec "$LPA" -u build3.py silent ;;
    review) exec "$LPA" -u build3.py review ;;
    final) exec "$LPA" -u build3.py final ;;
    sample) exec "$LPA" -u voice3.py test ;;
    check-voice) exec "$LPA" -u voice3.py check ;;
    capture)
        "$LPA" -u model_check.py
        exec "$LPA" -u capture3.py "${2:-demo}" ;;
    *) printf 'Use bash build.sh silent, review, sample, check-voice, final, or capture [scene].\n' >&2;exit 2;;
esac
