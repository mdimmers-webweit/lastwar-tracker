# Windows bootstrap without git: Pi SSH access + handoff docs for Claude Code.
# Run in PowerShell:
#   irm https://raw.githubusercontent.com/mdimmers-webweit/lastwar-tracker/cursor/season-activity-kpi/ops/workstation/bootstrap.ps1 | iex
$ErrorActionPreference = 'Stop'
$base = 'https://raw.githubusercontent.com/mdimmers-webweit/lastwar-tracker/cursor/season-activity-kpi'
$work = Join-Path $env:USERPROFILE 'lastwar'
$sshDir = Join-Path $env:USERPROFILE '.ssh'
New-Item -ItemType Directory -Force $work, $sshDir | Out-Null

Write-Host '1/3 Key und Doku laden'
$key = Join-Path $sshDir 'lastwar_pi_ed25519'
Invoke-WebRequest "$base/ops/ssh/lastwar_pi_ed25519" -OutFile $key -UseBasicParsing
Invoke-WebRequest "$base/ops/ssh/lastwar_pi_ed25519.pub" -OutFile "$key.pub" -UseBasicParsing
Invoke-WebRequest "$base/HANDOFF.md" -OutFile (Join-Path $work 'HANDOFF.md') -UseBasicParsing
Invoke-WebRequest "$base/CLAUDE.md" -OutFile (Join-Path $work 'CLAUDE.md') -UseBasicParsing
# Unix line endings are required by OpenSSH for the key file.
[IO.File]::WriteAllText($key, ((Get-Content $key -Raw) -replace "`r`n", "`n"))
icacls $key /inheritance:r | Out-Null
icacls $key /grant:r "$($env:USERDOMAIN)\$($env:USERNAME):(R)" | Out-Null

Write-Host '2/3 SSH-Config (Host lastwar-pi)'
$cfg = Join-Path $sshDir 'config'
$block = @"

Host lastwar-pi 192.168.178.119
    HostName 192.168.178.119
    User admin
    IdentityFile ~/.ssh/lastwar_pi_ed25519
    IdentitiesOnly yes
"@
if (-not (Test-Path $cfg) -or -not (Select-String -Path $cfg -Pattern '^Host lastwar-pi' -Quiet)) {
    Add-Content -Path $cfg -Value $block -Encoding ascii
}

Write-Host '3/3 Test: Verbindung zum Pi'
ssh -o BatchMode=yes -o ConnectTimeout=8 -o StrictHostKeyChecking=accept-new lastwar-pi "echo Pi erreichbar"
Write-Host "Fertig. Claude Code im Ordner $work starten."
