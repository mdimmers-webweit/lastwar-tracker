#!/usr/bin/env bash
# Mo–Sa: Spende-Screenshots 30 Min VOR dem Tages-Reset (MEZ 02:30 / MESZ 03:30).
# Die Tagesliste beginnt beim Reset bei 0; ein Lauf danach misst nichts.
# Nur Capture — gelesen (OCR) wird in der 05:00-Pipeline.
# Sonntag übernimmt cron_sunday_prereset.sh. Cron ruft 02:30 und 03:30 auf,
# der Guard lässt nur das richtige Fenster durch.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"
export PATH="${HOME}/.local/bin:/usr/local/bin:/usr/bin:/bin:${PATH:-}"
log() { echo "[$(date '+%Y-%m-%d %H:%M:%S')] $*"; }

python3 -c '
from src.capture.base import game_now, in_prereset_window
raise SystemExit(0 if in_prereset_window(game_now(), 30, 7) else 1)
' || exit 0

log "=== Cron daily pre-reset: Spende ==="
START_EPOCH="$(date +%s)"
python3 scripts/adb_ensure.py --check || true
set +e
python3 lastwar_capture.py --mode donations
rc=$?
set -e
log "=== Cron daily pre-reset done (donations=$rc) ==="
if [[ "$rc" -ne 0 ]]; then
  python3 scripts/notify_pipeline.py --pipeline "Spende Pre-Reset" \
    --since "$START_EPOCH" --step "capture:donations=$rc" || log "notify_pipeline fehlgeschlagen"
  exit 1
fi
