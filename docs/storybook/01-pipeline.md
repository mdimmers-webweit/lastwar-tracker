# Pipeline: Capture · Analyze · Presence

## Zwei Phasen

1. **Capture** (`lastwar_capture.py` → `src/capture/*`)  
   ADB steuert das Tablet, scrollt Listen, schreibt PNGs + Manifeste nach `captures/YYYYMMDD/`.

2. **Analyze** (`lastwar_analyze.py` → `src/analyze/*`)  
   OCR (Tesseract zuerst, Claude Vision nur Fallback) → `results/*.result.json` → Google Sheets (`dawn_tracker`).

CLI immer aus dem Projekt-Root `~/lastwar`.

## Capture-Modi

| Mode | Zweck |
|------|--------|
| `kills` | Stärke → Kills-Rangliste (`staerke_kills`); treibt auch Members |
| `donations` | Stärke → Spende (`staerke_spende`) |
| `vs` | VS-Rang DawN + Gegner (`vs_rang` / `vs_opp`) |
| `season` | Saisonbeiträge (4 Kategorien, soft bei Offseason) |
| `presence` | Last-Online (Mitgliederliste) + Allianzgeschenk-Feed |
| `pre-dawn` | VS + Donations in einer Session (manuell; Cron nutzt Pipelines) |
| `all` | Kills + Donations + VS + Season (**ohne** presence) |

Presence läuft separat (Cron: soft-fail), damit ein Geschenk-/Mitglieder-Problem die Kern-Ranglisten nicht blockiert.

## Analyze-Modi (Auszug)

| Mode | Zweck |
|------|--------|
| `all` | Alles außer THP; **inkl. presence** |
| `presence` | Last-Online + Geschenke OCR → Results / Dashboard-Block |
| `thp` | DS-THP aus Google Drive (Cron: Freitag) |
| `members` / `kills` / `donations` / `vs` / `season` | Sheet-Tabs |
| `ocr-issues` / `sync-corrections` | Namenspflege |

## Presence im Detail

- **Capture** (`src/capture/presence.py`): Allianz → Mitglieder (Last-Online-Texte) und Allianzgeschenk (Feed scrollen).
- **Analyze** (`src/analyze/presence.py`): Offline-Stunden parsen (`vor N Std` / Min / Tag / online, auch eng `Vor8Std.`); Geschenk-Events Namen zuordnen; Flag ab **≥8h** offline. Historie in `results/presence_history.json` (ein Snapshot je `members_online` Result) → Abwesenheitszähler pro ISO-/VS-Woche.
- **Dashboard**: Block `presence` in `dashboard.json` via `scripts/export_dashboard_json.py` → Overview-Widgets (Offline, Abwesenheiten ≥8h/Woche, VS-Zyklus-Total) + Tab **Präsenz**.

Mitgliederliste **`DawN - Base`** kommt weiter aus **Kills** (Active + neue Namen; nur Spalten A–C), nicht aus Presence.
