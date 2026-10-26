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

## Env (Auszug)

| Variable | Rolle |
|----------|--------|
| `LASTWAR_TABLET_IP` | Default oft `192.168.178.167` |
| `LASTWAR_TABLET_PORT` | Wireless-ADB (kann nach Reboot wechseln) |
| `LASTWAR_NO_RESTART` | Kein force-stop/Restart |
| `LASTWAR_VS_ONLY_DATE` | Morning-Pipeline: nur dieser VS-Spieltag |

## Artefakte vs. Repo

| Was | Wo |
|-----|-----|
| Chat-Transcripts / Agent-Prompts | nur `~/.cursor/…` — **nicht** im Repo |
| Dieses Storybook | `docs/storybook/` — **im** Repo |
| Agent-Kurzregeln | `CLAUDE.md` — im Repo |
