#!/usr/bin/env bash
# Mo–Sa 05:00: Capture + Analyze + Maintain
# - Montag: nur Spende + Kills
# - Di–Sa: Kills → Season → VS(Vortag) → Spende einzeln (VS-Fail blockiert Spende nicht)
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
  return "$rc"
}

# 1=Mo … 7=So (Europe/Berlin)
DOW="$(
  python3 - <<'PY'
from src.capture.base import game_now
print(game_now().isoweekday())
PY
)"

log "=== Cron morning pipeline start (dow=$DOW) ==="

python3 scripts/adb_ensure.py --check || true

cap_rc=0
an_rc=0

if [[ "$DOW" -eq 1 ]]; then
  log "Montag: Capture nur kills + donations"
  unset LASTWAR_VS_ONLY_DATE || true
  run_cap kills || cap_rc=1
  run_cap donations || cap_rc=1

  set +e
  python3 lastwar_analyze.py --mode kills
  ak_rc=$?
  python3 lastwar_analyze.py --mode donations
  ad_rc=$?
  python3 lastwar_analyze.py --mode thp
  set -e
  if [[ "$ak_rc" -ne 0 || "$ad_rc" -ne 0 ]]; then
    an_rc=1
  fi
  log "analyze kills=$ak_rc donations=$ad_rc"
else
  VORTAG="$(
    python3 - <<'PY'
from datetime import timedelta
from src.capture.base import game_date_at, game_now
print((game_date_at(game_now()) - timedelta(days=1)).isoformat())
PY
  )"
  export LASTWAR_VS_ONLY_DATE="$VORTAG"
  log "Di–Sa: einzeln, LASTWAR_VS_ONLY_DATE=$LASTWAR_VS_ONLY_DATE"

  # Einzeln: VS-Fail darf Spende nicht verhindern
  run_cap kills || cap_rc=1
  run_cap season || true   # Offseason → oft skip/ok
  run_cap vs || cap_rc=1
  run_cap donations || cap_rc=1

  set +e
  python3 lastwar_analyze.py --mode all
  an_rc=$?
  python3 lastwar_analyze.py --mode thp
  set -e
  log "analyze exit=$an_rc"
fi

set +e
python3 lastwar_maintain.py
mt_rc=$?
set -e
log "maintain exit=$mt_rc"

log "=== Cron morning pipeline done (cap=$cap_rc an=$an_rc mt=$mt_rc) ==="
if [[ "$cap_rc" -ne 0 || "$an_rc" -ne 0 ]]; then
  exit 1
fi
exit 0
