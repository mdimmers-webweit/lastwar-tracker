# Ops-Dashboard (`dawn-dashboard/`)

Vanilla HTML/JS/CSS. Tabs u. a.: Overview, Kills, Donations, VS, Gegner, Season, Events, Activity, **Präsenz**, Links, Config.

Daten: `dawn-dashboard/data/dashboard.json` (+ `vs_weeks.json`, `links.json`), erzeugt/aktualisiert von `scripts/export_dashboard_json.py`.

## Overview-Widgets (Kern)

- **Champion** — Regeln aus `vs_weeks[].champion(s)`; Tages-Treffer unter der Woche, Wochen-Sieger erst am Sonntag (Spieltag)
- **Unter Quote** — nur aktuelle VS-/ISO-Wochen-Tageswerte (gleiche Wochengrenze wie Champion); leer bis Wochen-Spalten existieren
- Top Spende, Wenig aktiv, Pulse (inkl. Offline ≥8h / Ohne Geschenk)
- Presence-Kurzlisten (Offline-Zeiten, Geschenke / Ohne Geschenk)
- **Abwesenheiten ≥8h / Woche** (pro Mitglied: Anzahl Sightings offline ≥8h in der aktuellen ISO-/VS-Woche) + KPI **Gesamtabwesenheiten VS-Zyklus** (= Wochensumme)
- Activity-Verlauf, VS-Vergleich kompakt, Watchlist, Save-Push (nur Save-Wochen)

## Tab Präsenz

Ausführliche Presence-Ansicht (Last-Online + Geschenk-Events), gleiche Filter-Familie wie Overview für Presence.

## Filter

Persistenz `dawn-dashboard-filters-v4` (localStorage). Filterbar u. a.: Overview, Kills, Donations, VS, Season, Activity, **presence**.  
Overview-Filter: Suche / Rolle / Active / Offline-Schwellen / Geschenke — VS-Flag-Filter nur auf dem VS-Tab.

## Wochen-Reset-Semantik

Montag kein Capture → Dashboard-Woche spiegelt abgeschlossene VS-Woche bis neue Tages-Spalten da sind. Champion- und Unter-Quote-Listen beziehen sich auf **diese** Woche, nicht auf Vorwochen-Flags (`vs_flag`).
