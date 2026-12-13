# Cron-Plan (Europe/Berlin)

Quelle der Wahrheit: [`scripts/crontab`](../../scripts/crontab) + Pipeline-Scripts.
Install: `crontab /home/admin/lastwar/scripts/crontab`.

Spiel-Reset: **03:00 MEZ / 04:00 MESZ** (`game_date()` / `game_now()` in `src/capture/base.py`).

## Wochenübersicht Capture

| Tag | Capture | Inhalt |
|-----|---------|--------|
| **Mo** | **kein Night-Pipeline-Capture** | Overview-/Wochengrenze; `members-online` 8h läuft trotzdem |
| **Di–Sa** | **05:00** `cron_morning_pipeline.sh` | VS (Vortag via `LASTWAR_VS_ONLY_DATE`) + Spende + Season(soft) + Presence(soft, inkl. Geschenke); **Kills nur Do**; **THP nur Fr** (Analyze) |
| **So** | **30 Min vor Reset** `cron_sunday_prereset.sh` | VS + Spende + **Kills** + Season/Presence; Guard: nur im richtigen MEZ/MESZ-Fenster (Cron 02:30 + 03:30) |
| **täglich** | **01:00 / 09:00 / 17:00** `cron_members_online.sh` | Nur Last-Online (`--mode members-online`), soft; Analyze presence + Dashboard-Deploy |

### Merkliste

- **Kills:** Donnerstag (Morgen) + Sonntag (Pre-Reset)
- **Spende:** Di–So
- **VS:** Di–So (So vor Reset; Di–Sa Vortag)
- **THP/Wachstum:** Freitag (Drive-Analyze in Morning-Pipeline)
- **Presence (Geschenke):** Di–So soft (`|| true`) in Night-Pipelines
- **Last-Online:** alle 8h (`members-online`); Abwesenheitsschwelle **≥8h**
- **Montag:** Skip Morning-/Pre-Reset-Pipeline; 8h-Online-Cron aktiv

## Nebenjobs

| Cron | Script |
|------|--------|
| `*/2` | `adb_ensure.py --keep-awake` |
| `*/15` | `adb_ensure.py --check` |
| `0 1,9,17 * * *` | `cron_members_online.sh` (Last-Online) |
| vor Pipelines | zusätzliche ADB-Checks |

Logs: `cron.log` im Projekt-Root.

## Benachrichtigungen

Jede Pipeline (Morning, Sonntag, Members-Online) schickt am Ende genau eine Summary über `scripts/notify_pipeline.py` (gleiche Kanäle wie Alerts: ntfy + SMTP):

- **✅ OK**: alle Steps exit 0 (leise, ntfy-Priorität 2).
- **⚠️ OK mit Warnungen**: nur Roster-Audit exit 3 (OCR-Namen ohne Base-Match).
- **❌ Fehler**: jeder andere Exit ≠ 0, inkl. Deploy exit 3 (Dashboard veröffentlicht, Daten aber veraltet).

Abschalten der ✅/⚠️-Meldungen: `"success_notify": false` in `config/notify.json`. Capture-Fehler-Alerts bleiben wie gehabt (Cooldown 6h pro Betreff).

Exit-Codes: `verify_roster_completeness.py` 3 = fehlende Namen, 1 = Audit kaputt; `export_dashboard_json.py` 3 = degraded (CSV-Fallback/Presence ohne Roster); `deploy_dawn_dashboard.sh` 3 = publiziert, aber stale. Sheets-Reads laufen über `RetryHTTPClient` (429/5xx Backoff 5→15→30→65→65 s).

## Tagsüber

Nacht-Cron bleibt primär für VS/Spende/Kills. **Last-Online alle 8h** ist freigegeben (inkl. 09/17). Anderes Capture tagsüber nur mit explizitem OK (force-stop killt Kämpfe). Play-Fenster: `LASTWAR_NO_RESTART=1`.
