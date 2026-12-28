#!/usr/bin/env bash
# Di–Sa 05:00: Capture + Analyze + Maintain (Montag: No-Op — kein Capture)
# - Di–Sa: VS(Vortag) + Season(soft) + Presence(soft); Spende nur OCR (Capture vor Reset)
# - Kills nur Donnerstag
# - THP/Wachstum nur Freitag (Drive)
#
# Logging: nur stdout (Cron leitet nach cron.log um) — kein tee-Doppel.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"
export PATH="${HOME}/.local/bin:/usr/local/bin:/usr/bin:/bin:${PATH:-}"

ts() { date '+%Y-%m-%d %H:%M:%S'; }
log() { echo "[$(ts)] $*"; }

run_cap() {
  local mode="$1"
  log "→ capture --mode $mode"
  set +e
  python3 lastwar_capture.py --mode "$mode"
  local rc=$?
  set -e
  log "← capture $mode exit=$rc"
  STEP_ARGS+=(--step "capture:$mode=$rc")
  return "$rc"
}

STEP_ARGS=()
START_EPOCH="$(date +%s)"

# 1=Mo … 7=So (Europe/Berlin)
DOW="$(
  python3 - <<'PY'
from src.capture.base import game_now
print(game_now().isoweekday())
PY
)"

log "=== Cron morning pipeline start (dow=$DOW) ==="

# Montag: kein Capture (Spende/VS/Kills laufen Di–So bzw. Do+So)
if [[ "$DOW" -eq 1 ]]; then
  log "Montag: Skip (kein Capture, kein Analyze)"
  log "=== Cron morning pipeline done (skip) ==="
  exit 0
fi

# Sonntag gehört in cron_sunday_prereset.sh, nicht hier
if [[ "$DOW" -eq 7 ]]; then
  log "Sonntag: Skip morning — Pre-Reset-Script zuständig"
  log "=== Cron morning pipeline done (skip) ==="
  exit 0
fi

python3 scripts/adb_ensure.py --check || true

VORTAG="$(
  python3 - <<'PY'
from datetime import timedelta
from src.capture.base import game_date_at, game_now
print((game_date_at(game_now()) - timedelta(days=1)).isoformat())
PY
)"
export LASTWAR_VS_ONLY_DATE="$VORTAG"
log "Di–Sa: LASTWAR_VS_ONLY_DATE=$LASTWAR_VS_ONLY_DATE"

cap_rc=0

# Kills nur Donnerstag
if [[ "$DOW" -eq 4 ]]; then
  run_cap kills || cap_rc=1
fi

run_cap season || true   # Offseason → oft skip/ok
run_cap vs || cap_rc=1
# Spende: Screenshots kommen aus cron_daily_prereset.sh (vor dem Reset), hier nur OCR.
run_cap presence || true

set +e
python3 lastwar_analyze.py --mode all
an_rc=$?
STEP_ARGS+=(--step "analyze=$an_rc")
# THP/Wachstum nur Freitag
if [[ "$DOW" -eq 5 ]]; then
  log "Freitag: THP/Wachstum aus Drive"
  python3 lastwar_analyze.py --mode thp
  thp_rc=$?
  STEP_ARGS+=(--step "analyze:thp=$thp_rc")
fi
set -e
log "analyze exit=$an_rc"

set +e
python3 lastwar_maintain.py
mt_rc=$?
set -e
log "maintain exit=$mt_rc"
STEP_ARGS+=(--step "maintain=$mt_rc")

log "=== Cron morning pipeline done (cap=$cap_rc an=$an_rc mt=$mt_rc) ==="
python3 scripts/health_check.py || log "Health-Check: Lücken gemeldet"
python3 scripts/notify_pipeline.py --pipeline "Morning-Pipeline (dow=$DOW)" \
  --since "$START_EPOCH" "${STEP_ARGS[@]}" || log "notify_pipeline fehlgeschlagen"
if [[ "$cap_rc" -ne 0 || "$an_rc" -ne 0 ]]; then
  exit 1
fi
exit 0
