#!/usr/bin/env bash
# Re-enter the saved, simulated demo in its own writable session.
set -euo pipefail
source env.sh
export SCENE=$1 TAKES=recordings/retake_$1 LPA_PORT=$2 ARCHIVE=1
export RESUME_RESULTS=$(date +%Y%m%d_%H%M%S)
mkdir -p "run/sessions/$RESUME_RESULTS"
cp -r run/sessions/20261218_154207/20261218-154417-b6ad0b "run/sessions/$RESUME_RESULTS/"
bash build.sh capture
