# Cron-Plan (Europe/Berlin)

Quelle der Wahrheit: [`scripts/crontab`](../../scripts/crontab) + Pipeline-Scripts.
Install: `crontab /home/admin/lastwar/scripts/crontab`.

Spiel-Reset: **03:00 MEZ / 04:00 MESZ** (`game_date()` / `game_now()` in `src/capture/base.py`).

## Wochenübersicht Capture

| Tag | Capture | Inhalt |
|-----|---------|--------|
| **Mo** | **kein Capture** | Overview-/Wochengrenze; nothing vor Reset übrig |
| **Di–Sa** | **05:00** `cron_morning_pipeline.sh` | VS (Vortag via `LASTWAR_VS_ONLY_DATE`) + Spende + Season(soft) + Presence(soft); **Kills nur Do**; **THP nur Fr** (Analyze) |
| **So** | **30 Min vor Reset** `cron_sunday_prereset.sh` | VS + Spende + **Kills** + Season/Presence; Guard: nur im richtigen MEZ/MESZ-Fenster (Cron 02:30 + 03:30) |

### Merkliste

- **Kills:** Donnerstag (Morgen) + Sonntag (Pre-Reset)
- **Spende:** Di–So
- **VS:** Di–So (So vor Reset; Di–Sa Vortag)
- **THP/Wachstum:** Freitag (Drive-Analyze in Morning-Pipeline)
- **Presence:** Di–So soft (`|| true`)
- **Montag:** Skip Capture + Analyze in Morning-Pipeline

## Nebenjobs

| Cron | Script |
|------|--------|
| `*/2` | `adb_ensure.py --keep-awake` |
| `*/15` | `adb_ensure.py --check` |
| vor Pipelines | zusätzliche ADB-Checks |

Logs: `cron.log` im Projekt-Root.

## Tagsüber

Nacht-Cron ist primär. **Kein Capture tagsüber ohne explizites OK** (force-stop killt Kämpfe). Play-Fenster: `LASTWAR_NO_RESTART=1`.
