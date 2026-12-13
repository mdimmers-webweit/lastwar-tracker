#!/usr/bin/env bash
# Pull pushed changes for the checked-out branch (fast-forward only).
# Skips when the work tree has local changes, so nothing is overwritten.
set -uo pipefail
cd "$(dirname "$0")/.."
ts() { date "+%Y-%m-%d %H:%M:%S"; }
if [ -n "$(git status --porcelain --untracked-files=no)" ]; then
  echo "[$(ts)] git-autopull: lokale Änderungen, übersprungen"; exit 0
fi
before="$(git rev-parse HEAD)"
if ! git pull -q --ff-only 2>&1; then
  echo "[$(ts)] git-autopull: FEHLER (kein Fast-Forward oder Netz)"; exit 1
fi
after="$(git rev-parse HEAD)"
[ "$before" != "$after" ] && echo "[$(ts)] git-autopull: $before -> $after"
exit 0
