# Windows bootstrap: Pi SSH access + handoff docs for Claude Code.
# Needs git and a GitHub login (the Pi key is in the private repo lastwar-secrets).
# Run in PowerShell:
#   irm https://raw.githubusercontent.com/mdimmers-webweit/lastwar-tracker/cursor/season-activity-kpi/ops/workstation/bootstrap.ps1 | iex
$ErrorActionPreference = 'Stop'
$base = 'https://raw.githubusercontent.com/mdimmers-webweit/lastwar-tracker/cursor/season-activity-kpi'
$work = Join-Path $env:USERPROFILE 'lastwar'
New-Item -ItemType Directory -Force $work | Out-Null
Write-Host '1/2 Doku laden'
Invoke-WebRequest "$base/HANDOFF.md" -OutFile (Join-Path $work 'HANDOFF.md') -UseBasicParsing
Invoke-WebRequest "$base/CLAUDE.md" -OutFile (Join-Path $work 'CLAUDE.md') -UseBasicParsing
Write-Host '2/2 Key aus privatem Repo holen, SSH einrichten, Pi testen'
$fetch = Join-Path $env:TEMP 'lastwar_fetch_key.ps1'
Invoke-WebRequest "$base/ops/workstation/fetch_key.ps1" -OutFile $fetch -UseBasicParsing
& $fetch
Write-Host "Fertig. Claude Code im Ordner $work starten."
