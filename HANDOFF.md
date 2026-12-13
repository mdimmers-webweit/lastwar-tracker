# Übergabe: Stand der Arbeit am Last War Tracker (13.12.2026)

Für jede neue Claude-Sitzung, egal auf welchem Rechner: zuerst diese Datei und `CLAUDE.md` lesen.
Der komplette bisherige Chat liegt nur auf dem Pi als Export in `~/lastwar/handoff/session-export-20261213.zip` (Transkript als JSONL).

## Regeln des Nutzers
- Keine Remote Control, niemals.
- Erst prüfen, dann behaupten. Vermutungen als Vermutung kennzeichnen.
- `DawN - Base`: nie neu aufbauen, nur Active pflegen und neue anhängen; keine Spalten rechts von C.
- Secrets (`config/api_key.txt`, `config/google_service_account.json`, `config/notify.json`) nicht anfassen, nicht committen.
- Repo ist öffentlich. Fremde uncommittete Änderungen nicht committen. SSH-Key-Commit `db4e2b8` (Branch `cursor/season-activity-kpi`) nicht pushen.

## Tablet / ADB
- Fire HD 10 (KFTUWI) nutzt eine zufällige WLAN-MAC, daher wechselt die IP (.98, .167, .151, wieder .167). Feste IP in der Fritzbox hält nicht.
- `src/capture/base.py`: `discover_tablet()` sucht das Tablet per mDNS und :5555-Scan, erkennt es am Modell und speichert die IP in `config/tablet_ip.txt`. Tests: `tests/test_tablet_discovery.py`.
- Lücke: Nach einem Tablet-Neustart ist :5555 zu; dann muss WLAN-Debugging von Hand an.
- USB über den StarTech-Hub funktioniert nicht (Kernel-Fehler -71, Hub wird nicht erkannt). Zuletzt ging USB am 04.08.2026. Offen.
- Die ADB-Prüfung warnt nicht, wenn nur USB fehlt (vorgeschlagen, nicht gebaut).
- Capture-Pause: `config/capture_pause_until.txt` (ISO-Zeit) lässt `lastwar_capture.py` überspringen. Captures starten das Spiel neu und können die Sitzung des Nutzers unterbrechen.
- Systemlog bleibt seit 01.12. über Neustarts erhalten (`/etc/systemd/journald.conf.d/50-persistent.conf`).

## Daten / Auswertung
- Abwesenheiten werden als Episoden gezählt (nicht pro Capture). Für Mitglieder, die das Spiel ausblendet, gilt eine Untergrenze.
- Season-Erfassung läuft täglich bis zum Listenende. Offen: Rang 1 bis 4 fehlen in drei der vier Kategorien.
- R4 werden nicht ausgewertet. Inaktiv gesetzt: Heinsel, Paladino, Knives, Buckioio, CANONDA. Neu: EXPERT1. Namen: ClønE, Fé10, ßKATERINA ß, FaulerGrummelkopf, NocBerserk.
- Health-Check (`scripts/health_check.py`) meldet Datenlücken nach jedem Cron-Lauf.

## Uncommittet auf dem Pi
- Geänderte Dateien, Backups jeweils als `*.bak-20261128` / `*.bak-20261201`.
- Tests: `python3 -m unittest discover -s tests -t .` (36 grün am 01.12.).
