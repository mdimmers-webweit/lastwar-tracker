# Last War Tracker: Arbeitsplatz-Einstieg

Dieser Branch (`handoff`) ist der Einstieg auf jedem Rechner. Code und Daten laufen auf dem Raspberry Pi.

1. Einmalig: `ops/workstation/setup.ps1` (Windows) oder `ops/workstation/setup.sh` (Mac/Linux) ausführen.
2. Danach Zugriff per `ssh lastwar-pi` (Projekt `~/lastwar`).
3. Vor jeder Arbeit `HANDOFF.md` lesen. Am Ende jeder Arbeitssitzung `HANDOFF.md` aktualisieren, committen und den Branch `handoff` pushen.

Regeln: keine Remote Control. Kein Claude auf dem Pi. Erst prüfen, dann behaupten.

---

# Last War Tracker

ADB-Capture + hybride OCR (Tesseract zuerst, Claude Vision nur als Fallback) → Google Sheets (`dawn_tracker`).

## Arbeitsverzeichnis

Immer aus dem Projekt-Root `~/lastwar` arbeiten (nicht aus `src/`).

## Befehle

```bash
# Capture
python3 lastwar_capture.py --mode all|kills|donations|vs|pre-dawn [--debug] [--dry-run]
python3 lastwar_capture.py --test-notify

# Analyze
python3 lastwar_analyze.py --mode all|members|kills|donations|vs|ocr-issues|sync-corrections
```

Abhängigkeiten: `pillow gspread google-auth anthropic pytesseract`, plus `adb` und `tesseract-ocr`.

## Architektur

- `lastwar_capture.py` → `src/capture/*` — Tablet steuern, Screenshots + Manifeste in `captures/YYYYMMDD/`
- `lastwar_analyze.py` → `src/analyze/*` — OCR → `results/*.result.json` → Sheet-Tabs
- `src/notify.py` — Mail/Telegram-Alerts bei ADB-/Capture-Fehlern
- `scripts/adb_ensure.py` — ADB-Healthcheck

Workflows: **Kills** (`staerke_kills`), **Donations** (`staerke_spende`), **VS** (`vs_rang`, Mo–Sa).
Mitgliederliste **`DawN - Base`** wird aus Kills fortgeschrieben (Active + neue Namen; nur Spalten A–C).

## Konventionen

- Spieltag-Reset: 03:00 MEZ / 04:00 MESZ (`game_date()` in `src/capture/base.py`, TZ `Europe/Berlin`)
- Listenende: dhash der Listenregion (3 nahezu unveränderte Frames)
- Namens-Matching: `name_key()` + Similarity; Korrekturen via Sheet *Name Corrections* / `config/name_corrections.json`
- Sheet-Zugriff fest über `SHEET_ID` in `src/analyze/base.py` (nicht per Name öffnen)
- Vision-Modell: `claude-haiku-4-5` nur bei unklaren lokalen OCR-Ergebnissen
- Cron kurz **vor** Spiel-Reset für VS/Donations; Kills nach Reset; Analyze danach — Details in `README.md`

## Secrets / Runtime (nicht committen, nicht anfassen ohne Bedarf)

`config/api_key.txt`, `config/google_service_account.json`, `config/notify.json` — Geheimnisse.
Laufzeit: `captures/`, `screenshots/`, `results/`, `*.log`, `capture.lock`.
Env: `LASTWAR_TABLET_IP` (Default `192.168.178.98`).

## Beim Ändern beachten

- Capture und Analyze getrennt halten; gemeinsame Helfer in `src/*/base.py`
- `DawN - Base`: nie neu aufbauen, nur Active pflegen und neue anhängen; keine Spalten rechts von C anfassen
- Keine Secrets in Code oder Logs schreiben
- Inline-Imports in den Entry-Points nur für Workflow-Module (Lazy-Load) — neue Module analog
