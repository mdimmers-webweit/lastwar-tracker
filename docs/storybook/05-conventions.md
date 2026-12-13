# Konventionen (Agent & Betrieb)

Vollständige Kurzreferenz: Root-[`CLAUDE.md`](../../CLAUDE.md).

## Muss

- Arbeitsverzeichnis: `~/lastwar` (nicht `src/`)
- Capture und Analyze getrennt; Helfer in `src/*/base.py`
- TZ: **Europe/Berlin** inkl. DST für Spieltag
- Sheet fest über `SHEET_ID` (`src/analyze/base.py`), nicht per Name öffnen
- **`DawN - Base`:** nie neu aufbauen; nur Active + neue Namen; **nur Spalten A–C**
- Secrets nicht committen / nicht loggen: `config/api_key.txt`, `google_service_account.json`, `notify.json`
- Runtime nicht versionieren: `captures/`, `screenshots/`, `results/`, `*.log`, `capture.lock`
- **Kein Tag-Capture ohne explizites OK**; sonst `LASTWAR_NO_RESTART=1` im Play-Fenster
- Vision nur Fallback: Modell `claude-haiku-4-5`

## Host vs. Tablet (nicht verwechseln)

| Gerät | Adresse | Wofür |
|-------|---------|--------|
| **Pi** `lastwar-pi` | `192.168.178.119` (MAC `2C:CF:67:D3:EE:C1`, FritzBox-Dauerlease) | Cursor Remote SSH / Login. Auch: `lastwar-pi.local`, `lastwar-pi.fritz.box` |
| **Fire-Tablet** | Default `192.168.178.167` (`LASTWAR_TABLET_IP`) | ADB-Capture only |

„Workspace disconnected“ = Cursor hat die SSH-Session zum Pi verloren (oft nach Reboot/IP-Wechsel). Fix auf dem **Mac/PC**: SSH-Host auf `.119` oder Hostname umstellen — das ändert man nicht von innen auf dem Pi. Capture-Code kennt die Pi-IP nicht; `LASTWAR_TABLET_IP` nie auf `.119` setzen.

## Env (Auszug)

| Variable | Rolle |
|----------|--------|
| `LASTWAR_TABLET_IP` | Fire-Tablet (Default oft `192.168.178.167`) — **nicht** die Pi-IP |
| `LASTWAR_TABLET_PORT` | Wireless-ADB (kann nach Reboot wechseln) |
| `LASTWAR_NO_RESTART` | Kein force-stop/Restart |
| `LASTWAR_VS_ONLY_DATE` | Morning-Pipeline: nur dieser VS-Spieltag |

## Artefakte vs. Repo

| Was | Wo |
|-----|-----|
| Chat-Transcripts / Agent-Prompts | nur `~/.cursor/…` — **nicht** im Repo |
| Dieses Storybook | `docs/storybook/` — **im** Repo |
| Agent-Kurzregeln | `CLAUDE.md` — im Repo |
