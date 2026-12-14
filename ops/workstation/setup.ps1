# One-time workstation setup (Windows) for the Last War Tracker.
# From the repo root:  powershell -ExecutionPolicy Bypass -File .\ops\workstation\setup.ps1
# The Pi key lives in the private repo mdimmers-webweit/lastwar-secrets.
$ErrorActionPreference = 'Stop'
& (Join-Path $PSScriptRoot 'fetch_key.ps1')
