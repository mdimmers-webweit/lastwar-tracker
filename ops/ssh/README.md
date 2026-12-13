# SSH access to the Pi

Key pair for `admin@lastwar-pi` (no passphrase, ed25519). It is the only key in
`~/.ssh/authorized_keys` on the Pi; the former `webweit_rsa` entry was removed
on 2026-11-28 (backup: `~/.ssh/authorized_keys.bak-20261128` on the Pi).

Note: this repository is public, so the private key in this folder is public too.

## Client setup (macOS)

```bash
cp ops/ssh/lastwar_pi_ed25519 ~/.ssh/ && chmod 600 ~/.ssh/lastwar_pi_ed25519
cp ops/ssh/lastwar_pi_ed25519.pub ~/.ssh/
```

`~/.ssh/config` (must come before any `Host *` block, first match wins):

```
Host lastwar-pi 192.168.178.119
    Hostname 192.168.178.119
    User admin
    IdentityFile ~/.ssh/lastwar_pi_ed25519
    IdentitiesOnly yes
    # bypass a password-manager agent configured under "Host *"
    IdentityAgent none
    ForwardAgent no
```

`lastwar-pi.local` (mDNS) was unreliable, hence the fixed IP. If the IP changes,
update `Hostname`.
