# One-time workstation setup (Windows) for the Last War Tracker.
# From the repo root:  powershell -ExecutionPolicy Bypass -File .\ops\workstation\setup.ps1
$ErrorActionPreference = 'Stop'
$repo = Resolve-Path (Join-Path $PSScriptRoot '..\..')
$sshDir = Join-Path $env:USERPROFILE '.ssh'
New-Item -ItemType Directory -Force $sshDir | Out-Null
Copy-Item (Join-Path $repo 'ops\ssh\lastwar_pi_ed25519') $sshDir -Force
Copy-Item (Join-Path $repo 'ops\ssh\lastwar_pi_ed25519.pub') $sshDir -Force
$key = Join-Path $sshDir 'lastwar_pi_ed25519'
icacls $key /inheritance:r | Out-Null   # OpenSSH rejects keys others can read
icacls $key /grant:r "$($env:USERDOMAIN)\$($env:USERNAME):(R)" | Out-Null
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
ssh -o BatchMode=yes -o ConnectTimeout=8 -o StrictHostKeyChecking=accept-new lastwar-pi "echo Pi erreichbar"
