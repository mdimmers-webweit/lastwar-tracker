#!/usr/bin/env bash
# One-time workstation setup (macOS/Linux) for the Last War Tracker.
# From the repo root:  bash ops/workstation/setup.sh
set -euo pipefail
repo="$(cd "$(dirname "$0")/../.." && pwd)"
mkdir -p ~/.ssh && chmod 700 ~/.ssh
install -m 600 "$repo/ops/ssh/lastwar_pi_ed25519" ~/.ssh/lastwar_pi_ed25519
install -m 644 "$repo/ops/ssh/lastwar_pi_ed25519.pub" ~/.ssh/lastwar_pi_ed25519.pub
if ! grep -q '^Host lastwar-pi' ~/.ssh/config 2>/dev/null; then
  cat >> ~/.ssh/config <<'CFG'

Host lastwar-pi 192.168.178.119
    HostName 192.168.178.119
    User admin
    IdentityFile ~/.ssh/lastwar_pi_ed25519
    IdentitiesOnly yes
    IdentityAgent none
CFG
fi
ssh -o BatchMode=yes -o ConnectTimeout=8 -o StrictHostKeyChecking=accept-new lastwar-pi 'echo Pi erreichbar'
