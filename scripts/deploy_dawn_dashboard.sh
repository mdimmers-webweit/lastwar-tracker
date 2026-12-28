#!/usr/bin/env bash
# Export Sheet → dawn-dashboard/data, publish to Cloudflare Pages site root
# (git@github.com:mdimmers-webweit/lastwar-dawn-important-links.git).
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
REPO_DIR="${DAWN_DASHBOARD_DEPLOY_REPO:-$ROOT/../lastwar-dawn-important-links-deploy}"
REMOTE="${DAWN_DASHBOARD_DEPLOY_REMOTE:-git@github.com:mdimmers-webweit/lastwar-dawn-important-links.git}"
BRANCH="${DAWN_DASHBOARD_DEPLOY_BRANCH:-main}"

cd "$ROOT"
# Export rc 3 = degraded (CSV-Fallback/Presence ohne Roster); Sheet-429 nach
# Retries = alte data/. In beiden Fällen UI publizieren, aber am Ende exit 3
# (EXIT_STALE), damit Maintain/Cron nicht ✓ melden.
EXIT_STALE=3
stale=0
set +e
export_out="$(python3 scripts/export_dashboard_json.py 2>&1)"
export_rc=$?
set -e
printf '%s\n' "$export_out"
if [[ "$export_rc" -eq 3 ]]; then
  echo "deploy_dawn_dashboard: export degraded — publishing, but reporting stale" >&2
  stale=1
elif [[ "$export_rc" -ne 0 ]]; then
  if printf '%s' "$export_out" | grep -qiE '429|Quota exceeded|RATE_LIMIT'; then
    echo "deploy_dawn_dashboard: export failed (Sheet 429) — publishing UI with existing data/, reporting stale" >&2
    stale=1
  else
    echo "deploy_dawn_dashboard: export failed (rc=$export_rc)" >&2
    exit "$export_rc"
  fi
fi

finish() {
  if [[ "$stale" -eq 1 ]]; then
    echo "deploy_dawn_dashboard: DONE but data STALE (export rc=$export_rc)" >&2
    exit "$EXIT_STALE"
  fi
  exit 0
}

if [[ ! -d "$REPO_DIR/.git" ]]; then
  rm -rf "$REPO_DIR"
  git clone --depth 1 -b "$BRANCH" "$REMOTE" "$REPO_DIR"
else
  git -C "$REPO_DIR" fetch origin "$BRANCH"
  git -C "$REPO_DIR" checkout "$BRANCH"
  git -C "$REPO_DIR" reset --hard "origin/$BRANCH"
fi

# Ops dashboard = site root. Keep config.json + functions/ for Important Links API.
cp "$ROOT/dawn-dashboard/index.html" \
   "$ROOT/dawn-dashboard/app.js" \
   "$ROOT/dawn-dashboard/styles.css" \
   "$REPO_DIR/"
# Season-Kartenplan (statische Seite + Bilder) als eigener Ordner.
rm -rf "$REPO_DIR/kartenplan"
if [[ -d "$ROOT/dawn-dashboard/kartenplan" ]]; then
  cp -r "$ROOT/dawn-dashboard/kartenplan" "$REPO_DIR/kartenplan"
fi
mkdir -p "$REPO_DIR/data" "$REPO_DIR/functions/api"
cp "$ROOT/dawn-dashboard/data/dashboard.json" \
   "$ROOT/dawn-dashboard/data/links.json" \
   "$ROOT/dawn-dashboard/data/vs_weeks.json" \
   "$REPO_DIR/data/"
# Season reward lists (EN default, DE variant).
for f in season5_rewards.csv season5_rewards_de.csv; do
  if [[ -f "$ROOT/dawn-dashboard/data/$f" ]]; then
    cp "$ROOT/dawn-dashboard/data/$f" "$REPO_DIR/data/"
  fi
done
if [[ -f "$ROOT/dawn-important-links/functions/api/config.js" ]]; then
  cp "$ROOT/dawn-important-links/functions/api/config.js" "$REPO_DIR/functions/api/config.js"
fi
# Keep root config.json vsWeeks in sync (champion rules + mode).
python3 - "$ROOT" "$REPO_DIR" <<'PY'
import json
import sys
from pathlib import Path

root = Path(sys.argv[1])
repo = Path(sys.argv[2])
weeks = json.loads((root / "dawn-dashboard" / "data" / "vs_weeks.json").read_text(encoding="utf-8"))
cfg_path = repo / "config.json"
cfg = json.loads(cfg_path.read_text(encoding="utf-8")) if cfg_path.is_file() else {}
cfg["vsWeeks"] = weeks.get("vsWeeks") or []
cfg_path.write_text(json.dumps(cfg, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
print(f"deploy: synced {len(cfg['vsWeeks'])} vsWeeks into config.json")
PY
rm -rf "$REPO_DIR/dashboard"

cd "$REPO_DIR"
git add -A
if git diff --cached --quiet; then
  echo "deploy_dawn_dashboard: no changes"
  finish
fi
git -c user.email='lastwar-bot@local' -c user.name='lastwar-bot' commit -m "Update Ops dashboard snapshot $(date -u +%Y-%m-%dT%H:%MZ)"
git push origin "HEAD:$BRANCH"
echo "deploy_dawn_dashboard: pushed → https://lastwar-dawn-important-links.pages.dev/"
finish
