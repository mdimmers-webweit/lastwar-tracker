# Last War Tracker: Arbeitsplatz-Einstieg

Der Branch `cursor/season-activity-kpi` ist der Arbeitsstand; der Pi holt ihn alle 10 Min per `scripts/git_autopull.sh`. Code und Daten laufen auf dem Raspberry Pi.

1. Einmalig: `ops/workstation/setup.ps1` (Windows) oder `ops/workstation/setup.sh` (Mac/Linux) ausführen.
2. Danach Zugriff per `ssh lastwar-pi` (Projekt `~/lastwar`).
3. Vor jeder Arbeit `HANDOFF.md` lesen. Am Ende jeder Arbeitssitzung `HANDOFF.md` aktualisieren, committen und pushen. Code-Änderungen ebenfalls über GitHub (push), nie direkt auf dem Pi editieren.

Regeln: keine Remote Control. Kein Claude auf dem Pi. Erst prüfen, dann behaupten.

---

# Last War Tracker

ADB-Capture + hybride OCR (Tesseract zuerst, Claude Vision nur als Fallback) → Google Sheets (`dawn_tracker`).

## Arbeitsverzeichnis

Immer aus dem Projekt-Root `~/lastwar` arbeiten (nicht aus `src/`).

## Befehle

```bash
# Capture
python3 lastwar_capture.py --mode all|kills|donations|vs|season|presence|members-online|pre-dawn [--debug] [--dry-run]
python3 lastwar_capture.py --test-notify

# Analyze
python3 lastwar_analyze.py --mode all|members|kills|donations|vs|season|presence|thp|ocr-issues|sync-corrections
```

Abhängigkeiten: `pillow gspread google-auth anthropic pytesseract`, plus `adb` und `tesseract-ocr`.

## Architektur

- `lastwar_capture.py` → `src/capture/*` — Tablet steuern, Screenshots + Manifeste in `captures/YYYYMMDD/`
- `lastwar_analyze.py` → `src/analyze/*` — OCR → `results/*.result.json` → Sheet-Tabs
- `src/notify.py` — Mail/Telegram-Alerts bei ADB-/Capture-Fehlern
- `scripts/adb_ensure.py` — ADB-Healthcheck
- `dawn-dashboard/` — Ops-UI (Overview, Präsenz, Champion/Unter-Quote); Deploy via `scripts/deploy_dawn_dashboard.sh` → Important-Links Pages

Workflows: **Kills** (`staerke_kills`), **Donations** (`staerke_spende`), **VS** (`vs_rang` / `vs_opp`), **Saisonbeiträge** (`season_*`), **Presence** (Last-Online + Allianzgeschenk).
Mitgliederliste **`DawN - Base`** wird aus Kills fortgeschrieben (Active + neue Namen; nur Spalten A–C).

Storybook (Workflows/Cron/Dashboard): `docs/storybook/`.

## Konventionen

- Spieltag-Reset: 03:00 MEZ / 04:00 MESZ (`game_date()` in `src/capture/base.py`, TZ `Europe/Berlin`)
- Listenende: dhash der Listenregion (3 nahezu unveränderte Frames)
- Namens-Matching: `name_key()` + Similarity; Korrekturen via Sheet *Name Corrections* / `config/name_corrections.json`
- Sheet-Zugriff fest über `SHEET_ID` in `src/analyze/base.py` (nicht per Name öffnen)
- Vision-Modell: `claude-haiku-4-5` nur bei unklaren lokalen OCR-Ergebnissen
- Cron (`scripts/crontab`): **Mo kein Night-Pipeline-Capture**; Di–Sa 05:00 Morning (VS Vortag + Spende + Season/Presence soft; **Kills nur Do**; **THP Fr**); So 30 Min vor Reset (VS + Spende + Kills + Season/Presence); **täglich 01/09/17** `members-online` (Last-Online, soft). Details: `docs/storybook/02-cron.md`
- Offline-Flag / Abwesenheiten: **≥8h**; Historie `results/presence_history.json`
- **Nacht-Cron ist primär** für VS/Spende/Kills. Last-Online-8h-Cron ist freigegeben. Anderes Capture tagsüber / Wettrüsten nur mit explizitem OK (force-stop killt laufende Kämpfe). Bei Bedarf `LASTWAR_NO_RESTART=1` (kein force-stop/Restart, Spiel bleibt nach Capture an).

## Secrets / Runtime (nicht committen, nicht anfassen ohne Bedarf)

`config/api_key.txt`, `config/google_service_account.json`, `config/notify.json` — Geheimnisse.
Laufzeit: `captures/`, `screenshots/`, `results/`, `*.log`, `capture.lock`.
**Host (dieser Pi):** Hostname `lastwar-pi`, LAN `192.168.178.119` (FritzBox-Dauerlease, MAC `2C:CF:67:D3:EE:C1`). Cursor/SSH: `lastwar-pi.local`, `lastwar-pi.fritz.box` oder `.119` — SSH-Host steht auf dem **Client-PC**, nicht im Repo. Nach DHCP-/Strom-Wechsel Cursor Remote neu verbinden.
Env (Tablet, nicht Pi): `LASTWAR_TABLET_IP` (Default `192.168.178.167`), `LASTWAR_TABLET_PORT` (Wireless-ADB, Default `37485`, kann nach Reboot wechseln); `LASTWAR_NO_RESTART=1` für Play-Fenster ohne force-stop. **Nie** `LASTWAR_TABLET_IP` auf die Pi-IP `.119` setzen.

## Beim Ändern beachten

- Capture und Analyze getrennt halten; gemeinsame Helfer in `src/*/base.py`
- `DawN - Base`: nie neu aufbauen, nur Active pflegen und neue anhängen; keine Spalten rechts von C anfassen
- Keine Secrets in Code oder Logs schreiben
- Inline-Imports in den Entry-Points nur für Workflow-Module (Lazy-Load) — neue Module analog
