# Fetches the Pi SSH key from the private repo mdimmers-webweit/lastwar-secrets
# (needs git and a GitHub login on this machine) and installs it in ~/.ssh.
$ErrorActionPreference = 'Stop'
$sshDir = Join-Path $env:USERPROFILE '.ssh'
$secrets = Join-Path $env:USERPROFILE 'lastwar-secrets'
New-Item -ItemType Directory -Force $sshDir | Out-Null
if (Test-Path (Join-Path $secrets '.git')) { git -C $secrets pull -q --ff-only }
else { git clone -q https://github.com/mdimmers-webweit/lastwar-secrets.git $secrets }
$key = Join-Path $sshDir 'lastwar_pi_ed25519'
if (Test-Path $key) { icacls $key /grant:r "$($env:USERDOMAIN)\$($env:USERNAME):(F)" | Out-Null }
Copy-Item (Join-Path $secrets 'ssh\lastwar_pi_ed25519') $key -Force
Copy-Item (Join-Path $secrets 'ssh\lastwar_pi_ed25519.pub') "$key.pub" -Force
# OpenSSH needs Unix line endings and a key only the owner can read.
[IO.File]::WriteAllText($key, ((Get-Content $key -Raw) -replace "`r`n", "`n"))
icacls $key /inheritance:r | Out-Null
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
