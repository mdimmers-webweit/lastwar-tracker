# SSH access to the Pi

The key pair for `admin@lastwar-pi` (ed25519, no passphrase) is kept in the
private repository `mdimmers-webweit/lastwar-secrets` (folder `ssh/`), not here.

Setup on a new machine (needs a GitHub login):

- Windows: `powershell -ExecutionPolicy Bypass -File .\ops\workstation\setup.ps1`
- macOS/Linux: `bash ops/workstation/setup.sh`

Both clone `lastwar-secrets` to `~/lastwar-secrets`, install the key in `~/.ssh`,
add `Host lastwar-pi` to `~/.ssh/config` and test the connection.
