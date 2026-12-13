#!/usr/bin/env bash
# Sonntag: VS + Spende + Kills (+ Season/Presence) 30 Min vor Wochen-Reset
# (MESZ 03:30 / MEZ 02:30). Kein VS-Event am Sonntag im Spiel, aber Capture
# vor Reset für den abgeschlossenen Samstag / Wochenabschluss.
# THP/Wachstum: Freitag (morning pipeline), nicht hier.
# Cron ruft 02:30 und 03:30 auf — Guard läuft nur im richtigen Fenster.
# Modi einzeln: ein Fail blockiert die restlichen Captures nicht.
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

TARGET="$(
  python3 - <<'PY'
from src.capture.base import game_now, minutes_before_reset
now = game_now()
th, tm = minutes_before_reset(30)
now_m = now.hour * 60 + now.minute
tgt = th * 60 + tm
if abs(now_m - tgt) > 7:
    raise SystemExit(1)
print(f"{th:02d}:{tm:02d}")
PY
)" || exit 0

log "=== Cron Sunday pre-reset start (target $TARGET) ==="
START_EPOCH="$(date +%s)"

python3 scripts/adb_ensure.py --check || true
unset LASTWAR_VS_ONLY_DATE || true

cap_rc=0
run_cap kills || cap_rc=1
run_cap season || true
run_cap vs || cap_rc=1
run_cap donations || cap_rc=1
run_cap presence || true

set +e
python3 lastwar_analyze.py --mode all
an_rc=$?
python3 lastwar_maintain.py
mt_rc=$?
set -e
log "analyze=$an_rc maintain=$mt_rc"
STEP_ARGS+=(--step "analyze=$an_rc" --step "maintain=$mt_rc")

log "=== Cron Sunday pre-reset done (cap=$cap_rc) ==="
python3 scripts/health_check.py || log "Health-Check: Lücken gemeldet"
python3 scripts/notify_pipeline.py --pipeline "Sonntag Pre-Reset" \
  --since "$START_EPOCH" "${STEP_ARGS[@]}" || log "notify_pipeline fehlgeschlagen"
if [[ "$cap_rc" -ne 0 || "$an_rc" -ne 0 ]]; then
  exit 1
fi
exit 0
