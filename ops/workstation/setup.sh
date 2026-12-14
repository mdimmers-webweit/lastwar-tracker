#!/usr/bin/env bash
# One-time workstation setup (macOS/Linux) for the Last War Tracker.
# The Pi key lives in the private repo mdimmers-webweit/lastwar-secrets (needs a GitHub login).
set -euo pipefail
secrets="$HOME/lastwar-secrets"
if [ -d "$secrets/.git" ]; then git -C "$secrets" pull -q --ff-only
else git clone -q https://github.com/mdimmers-webweit/lastwar-secrets.git "$secrets"; fi
mkdir -p ~/.ssh && chmod 700 ~/.ssh
install -m 600 "$secrets/ssh/lastwar_pi_ed25519" ~/.ssh/lastwar_pi_ed25519
install -m 644 "$secrets/ssh/lastwar_pi_ed25519.pub" ~/.ssh/lastwar_pi_ed25519.pub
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
