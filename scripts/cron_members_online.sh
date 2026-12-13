#!/usr/bin/env bash
# Alle 8h: nur Mitglieder Last-Online (soft-fail) + Presence-Analyze + Dashboard-Deploy.
# Geschenke bleiben auf Di–So Nacht-Pipelines (full presence).
# Logging: nur stdout (Cron → cron.log).
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"
export PATH="${HOME}/.local/bin:/usr/local/bin:/usr/bin:/bin:${PATH:-}"

ts() { date '+%Y-%m-%d %H:%M:%S'; }
log() { echo "[$(ts)] $*"; }

log "=== Cron members-online (nightly 01:00) start ==="
START_EPOCH="$(date +%s)"

python3 scripts/adb_ensure.py --check || true

set +e
python3 lastwar_capture.py --mode members-online
cap_rc=$?
log "capture members-online exit=$cap_rc"

python3 lastwar_analyze.py --mode presence
an_rc=$?
log "analyze presence exit=$an_rc"

# Export + Pages auch bei Capture-Fail, falls ältere Results neu aggregiert werden.
bash scripts/deploy_dawn_dashboard.sh
dep_rc=$?
log "deploy exit=$dep_rc"
set -e

log "=== Cron members-online done (cap=$cap_rc an=$an_rc dep=$dep_rc) ==="
python3 scripts/health_check.py || log "Health-Check: Lücken gemeldet"
python3 scripts/notify_pipeline.py --pipeline "Members-Online" --since "$START_EPOCH" \
  --step "capture:members-online=$cap_rc" --step "analyze:presence=$an_rc" \
  --step "deploy=$dep_rc" || log "notify_pipeline fehlgeschlagen"
# Soft-fail: Exit 0, damit Cron nicht als hart fehlgeschlagen zählt.
exit 0
