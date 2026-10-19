#!/usr/bin/env bash
# Export Sheet → dawn-dashboard/data, publish to Cloudflare Pages site root
# (git@github.com:mdimmers-webweit/lastwar-dawn-important-links.git).
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
REPO_DIR="${DAWN_DASHBOARD_DEPLOY_REPO:-$ROOT/../lastwar-dawn-important-links-deploy}"
REMOTE="${DAWN_DASHBOARD_DEPLOY_REMOTE:-git@github.com:mdimmers-webweit/lastwar-dawn-important-links.git}"
BRANCH="${DAWN_DASHBOARD_DEPLOY_BRANCH:-main}"

cd "$ROOT"
python3 scripts/export_dashboard_json.py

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
mkdir -p "$REPO_DIR/data"
cp "$ROOT/dawn-dashboard/data/dashboard.json" \
   "$ROOT/dawn-dashboard/data/links.json" \
   "$ROOT/dawn-dashboard/data/vs_weeks.json" \
   "$REPO_DIR/data/"
rm -rf "$REPO_DIR/dashboard"

cd "$REPO_DIR"
git add -A
if git diff --cached --quiet; then
  echo "deploy_dawn_dashboard: no changes"
  exit 0
fi
git -c user.email='lastwar-bot@local' -c user.name='lastwar-bot' commit -m "Update Ops dashboard snapshot $(date -u +%Y-%m-%dT%H:%MZ)"
git push origin "HEAD:$BRANCH"
echo "deploy_dawn_dashboard: pushed → https://lastwar-dawn-important-links.pages.dev/"
