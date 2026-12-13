# Last War Tracker

> **Für Claude auf einem neuen Rechner (Windows):** Führe in PowerShell
> `irm https://raw.githubusercontent.com/mdimmers-webweit/lastwar-tracker/cursor/season-activity-kpi/ops/workstation/bootstrap.ps1 | iex`
> aus. Das richtet den SSH-Zugang `ssh lastwar-pi` ein und legt `HANDOFF.md` und `CLAUDE.md`
> nach `%USERPROFILE%\lastwar`. Danach `HANDOFF.md` lesen (Stand, Regeln, offene Punkte).
> Mac/Linux: Repo klonen, `bash ops/workstation/setup.sh`.

Automatisierungs-Pipeline für die Allianz-Verwaltung im Mobile-Game **Last War**.
Das System erfasst per ADB Screenshots der spielinternen Ranglisten von einem
Android-Tablet, wertet sie mit **hybrider OCR** (lokal via Tesseract, **Claude
Vision** nur als Fallback bei unklaren Bildern) aus und schreibt die
aufbereiteten Daten in **Google Sheets**.

## Überblick

Die Pipeline besteht aus zwei Phasen, die über zwei CLI-Skripte gesteuert werden:

- **Capture** ([`lastwar_capture.py`](lastwar_capture.py) -> `src/capture/*`):
  Steuert das Android-Tablet per ADB, navigiert im Spiel, scrollt die
  Ranglisten und speichert Screenshots sowie ein JSON-Manifest pro Workflow.
- **Analyze** ([`lastwar_analyze.py`](lastwar_analyze.py) -> `src/analyze/*`):
  Liest die Manifeste, führt OCR durch (zuerst lokal per Tesseract, bei unklaren
  Screenshots Claude Vision), speichert Result-JSONs und baut daraus die
  einzelnen Google-Sheet-Tabs auf.

```mermaid
flowchart LR
  Tablet[Android Tablet] -->|"ADB screencap"| Capture[lastwar_capture.py]
  Capture -->|"PNG + Manifest JSON"| CapDir[captures/YYYYMMDD]
  CapDir --> Analyze[lastwar_analyze.py]
  Analyze -->|"lokale OCR (Tesseract)"| Results[results/*.result.json]
  Analyze -.->|"Fallback: Claude Vision"| Results
  Results --> Sheets[Google Sheets Tabs]
```

Datenfluss: `captures/` (Rohbilder + Manifest) -> `results/` (OCR-Ergebnisse) -> Google Sheets.

Erfasst werden drei Ranglisten: **Kills**, **Spende (Donations)** und **VS**.
Die Mitgliederliste (**`DawN - Base`**) wird aus der Kills-Erfassung fortgeschrieben.

## Verzeichnisstruktur

```
lastwar/
├── lastwar_capture.py      # Einstiegspunkt Phase 1 (Screenshots erfassen)
├── lastwar_analyze.py      # Einstiegspunkt Phase 2 (OCR + Sheets)
├── src/
│   ├── capture/            # Spielsteuerung & Screenshot-Erfassung
│   │   ├── base.py         # ADB, Navigation, Scroll-Logik, Lock
│   │   ├── kills.py        # Kills-Ranking
│   │   ├── donations.py    # Spende-Ranking
│   │   └── vs.py           # VS-Ranking (Mo–Sa, pro Tag)
│   └── analyze/            # OCR & Google-Sheet-Aufbau
│       ├── base.py         # gspread + Anthropic Client, Helfer
│       ├── local_ocr.py    # Lokale OCR (Tesseract) + Vision-Fallback-Orchestrierung
│       ├── members.py      # 'DawN - Base'-Tab (Active pflegen, neue anhaengen)
│       ├── kills.py        # Kills-Tab + Rang-Markierungen
│       ├── donations.py    # Donations-Tab
│       ├── vs.py           # VS-Tab
│       └── ocr_tools.py    # OCR-Issues & Name-Corrections-Sync
├── captures/YYYYMMDD/      # Rohbilder + Manifest-JSONs (Laufzeit)
├── results/                # OCR-Ergebnisse als *.result.json (Laufzeit)
├── screenshots/            # Temporäre Steuerungs-Screenshots (Laufzeit)
├── refs/                   # Referenzbilder (z. B. ref_quit.png, ref_city.png)
└── config/                 # API-Keys & Konfiguration (nicht versionieren!)
```

## Phase 1 – Capture (`src/capture`)

### `base.py` (gemeinsame Basis)

- **ADB-Verbindung**: `adb_verbinden()` pingt das Tablet, verbindet auf Port
  5555 und scannt bei Bedarf den ADB-Wireless-Port-Bereich (37000–44000).
- **City-Erkennung**: `match_city_state()` erkennt anhand cyanfarbener Pixel,
  ob der Spiel-Startbildschirm (Stadtansicht) aktiv ist.
- **State Machine**: `spiel_vorbereiten()` führt ggf. einen harten Neustart
  durch (`force-stop` + `monkey`), stellt über `ensure_city_view()` die
  Stadtansicht her und hält den Bildschirm an.
- **Scroll-Ende per dhash**: `capture_screenshots()` scrollt eine Liste, bis
  der perzeptuelle Hash (dhash) über 3 aufeinanderfolgende Screenshots quasi
  unverändert bleibt (Distanz < 8) — so wird das Listenende automatisch erkannt.
- **Lock**: `file_lock()` verhindert via `flock` parallele Capture-Läufe.
- **Quit-Dialog**: `match_quit()` erkennt den Beenden-Dialog per Referenzbild
  (`refs/ref_quit.png`) und bricht ihn ab.

### Workflow-Module

| Modul | Workflow-Key | Besonderheit |
|-------|--------------|--------------|
| `kills.py` | `staerke_kills` | Kills-Rangliste (liefert zugleich Namen + Allianz-Ränge für Members) |
| `donations.py` | `staerke_spende` | Spende-Rangliste |
| `vs.py` | `vs_rang` / `vs_opp` | Erfasst Mo–Sa, jeweils DawN (Your Alliance) und danach die ungefilterte Liste für Gegner. VS-Button per Farberkennung, Fallback feste Koordinaten. |

Jeder Workflow speichert am Ende ein Manifest (`save_manifest`) mit
`workflow`, `date`, Screenshot-Pfaden und `ocr_done: false`.

## Phase 2 – Analyze (`src/analyze`)

### `base.py` (gemeinsame Basis)

- **Google Sheets**: `get_spreadsheet()` / `get_or_create_worksheet()` über
  `gspread` + Service Account. Ziel-Spreadsheet: `dawn_tracker`.
- **Claude Vision (Fallback)**: `ask_claude()` sendet zugeschnittene, JPEG-
  komprimierte Bilder an das Modell `claude-haiku-4-5` und liefert JSON zurück
  (`parse_json` ist tolerant gegenüber Code-Fences). Wird nur noch für
  Screenshots aufgerufen, die die lokale OCR als unklar einstuft.
- **Namens-Normalisierung**: `name_key()` macht Namen vergleichbar (Unicode-
  Normalisierung, lowercase, nur `[a-z0-9]`).
- **Name-Corrections**: `load_name_corrections()` lädt Korrekturen primär aus
  dem Sheet-Tab *Name Corrections*, mit Fallback auf
  `config/name_corrections.json`.
- **Manifest-/Result-I/O**: `pending_manifests()`, `save_result()`,
  `list_result_files()` etc. verwalten den OCR-Status.

### `local_ocr.py` (hybride OCR)

Liest die Ranglisten-Screenshots **zuerst lokal per Tesseract**; nur unklare
Screenshots gehen an Claude Vision. Ablauf je Screenshot:

- **Zeilensegmentierung**: Karten werden über ihren dunklen Inhalt (Rang/Avatar/
  Name/Wert) erkannt — die hellen Lücken zwischen den Karten trennen die Zeilen.
  Robust gegen Scroll-Versatz; die grüne Eigen-Rang-Box wird ausgeschlossen.
- **Feld-OCR**: feste Spalten (Name, Wert, Allianz-Badge) werden zugeschnitten,
  hochskaliert und per **Otsu**-Schwellwert binarisiert. Zahlen mit Ziffern-
  Whitelist, Badge (`R1`–`R5`) separat. Der große konturierte **Rang** wird
  lokal nicht gelesen (unzuverlässig und stromabwärts unnötig).
- **Klarheits-Heuristik** (`is_clear`): Geister-Zeilen (kein numerischer Wert
  oder unplausibler Name) werden verworfen. Der Screenshot wird nur lokal
  akzeptiert, wenn genügend vollständige Zeilen übrig bleiben und deren Werte
  **absteigend** sind (die Listen sind nach Wert sortiert — das fängt verlesene
  Zahlen zuverlässig ab). Andernfalls → Vision-Fallback für diesen Screenshot.
- **Orchestrierung** (`ocr_screens`): wird von `kills.py`, `donations.py` und
  `vs.py` genutzt. Ist Tesseract nicht installiert, wird transparent komplett
  auf Vision zurückgefallen. Dank Scroll-Überlappung tauchen einzeln verworfene
  Zeilen in Nachbar-Screenshots wieder auf.

### Sheet-Module

- **`members.py`**: Pflegt den Member-Tab **`DawN - Base`** (Spalten
  `A=Role`, `B=Name`, `C=Active`, rechts weitere manuell gepflegte Spalten).
  Der Tab wird **nicht** neu aufgebaut: Member, die beim letzten Auslesen
  (neuestes Kills-Datum, `>= 2x` gesehen) vorkommen, werden auf `Active=1`
  gesetzt, nicht mehr vorkommende auf `Active=0` (kein Löschen). Neue Namen
  werden unten angehängt (`Role` aus Badge-OCR, `Name`, `Active=1`). OCR-Varianten
  werden per Similarity (>= 0.80) bestehenden Membern zugeordnet. **Nur die
  Spalten A–C werden geschrieben**, alle weiteren bleiben unberührt. Schutz:
  Liegen keine aktuellen Kills-Daten vor, wird `Active` nicht verändert.
- **`kills.py`**: OCR der Kills-Screenshots + **Kills**-Tab. Namen verweisen
  per Formel auf `'DawN - Base'!B…`.
- **`donations.py`**: OCR + **Donations**-Tab; färbt Werte unter 5.000 rot.
- **`vs.py`**: OCR + **VS**-Tab. Zusätzlich Gegner-Capture (`vs_opp`) und Tab
  **VS Compare** (DawN vs Opponent: Necessary / Unnecessary / Shortfall) plus
  **VS Opponent** (Gegnerliste der aktuellen Woche).
- **`ocr_tools.py`**: **OCR Issues**-Tab (nicht zuordenbare OCR-Namen mit
  Similarity-Vorschlag) sowie bidirektionaler Sync des **Name Corrections**-Tabs.

## Zentrale Konzepte

- **Spieltag**: Der Tageswechsel im Spiel erfolgt um **03:00 MEZ** (Winter) bzw.
  **04:00 MESZ** (Sommer). `game_date()` in `src/capture/base.py` nutzt
  `Europe/Berlin` inkl. DST. Läufe **vor** dem Reset zählen noch zum Vortag.
- **Listenende-Erkennung**: Über perzeptuellen dhash der Listenregion; kein
  zuverlässiger fester Screenshot-Zähler nötig.
- **Members-Quelle**: Die Mitgliederliste (`DawN - Base`) wird aus der
  Kills-Erfassung fortgeschrieben (Active-Flag + neue Namen). Andere Tabs
  verweisen per Formel `='DawN - Base'!B…` auf die Namensspalte.
- **Namens-Matching**: OCR liefert oft fehlerhafte Namen. Zuordnung auf
  bekannte Members erfolgt über exakten `name_key`-Match, dann über
  `SequenceMatcher`-Similarity (Schwellen 0.65–0.80 je nach Modul), zusätzlich
  manuelle Korrekturen über den *Name Corrections*-Tab.
- **Höchstwert pro Tag**: Bei mehreren Erfassungen desselben Tages gewinnt der
  höchste Wert je Member.

## Konfiguration

Im Ordner `config/` (enthält Geheimnisse, nicht ins VCS einchecken):

| Datei | Zweck |
|-------|-------|
| `api_key.txt` | Anthropic API-Key (eine Zeile) |
| `google_service_account.json` | Google Service-Account-Credentials |
| `name_corrections.json` | Fallback-Mapping fehlerhafter OCR-Namen |

Umgebungsvariablen:

- `LASTWAR_TABLET_IP` — IP-Adresse des Tablets (Default `192.168.178.98`).

Der Service-Account
(`lastwar-bot@outlook-sync-206719.iam.gserviceaccount.com`) benötigt
Schreibrechte (Editor) auf das Google Sheet. Verbunden wird fest über die
Spreadsheet-**ID** (`SHEET_ID` in `src/analyze/base.py`), da `open()` per Name
freigegebene Sheets über die Drive-Suche nicht zuverlässig findet.

## Voraussetzungen

- Python 3.10+
- `adb` (Android Platform Tools), Tablet mit aktiviertem ADB-Wireless
- **Tesseract OCR** (für die lokale OCR; fehlt es, läuft alles über Vision):

```bash
sudo apt install tesseract-ocr
```

- Python-Pakete:

```bash
pip install pillow gspread google-auth anthropic pytesseract
```

## Verwendung

Beide Skripte werden aus dem Projekt-Root (`~/lastwar`) ausgeführt.

### Capture

```bash
python3 lastwar_capture.py --mode all          # Kills + Donations + VS
python3 lastwar_capture.py --mode kills        # nur Kills
python3 lastwar_capture.py --mode donations    # nur Spende
python3 lastwar_capture.py --mode vs           # nur VS (Mo–Sa)
python3 lastwar_capture.py --mode all --debug  # mit Debug-Logs
python3 lastwar_capture.py --mode kills --dry-run  # ohne Taps
```

Bei `--mode all` wird das Spiel nur einmal neu gestartet; alle Workflows laufen
in einer Session.

### Analyze

```bash
python3 lastwar_analyze.py --mode all          # OCR + alle Sheets
python3 lastwar_analyze.py --mode members      # 'DawN - Base' pflegen (aus Kills-OCR)
python3 lastwar_analyze.py --mode kills
python3 lastwar_analyze.py --mode donations
python3 lastwar_analyze.py --mode vs
python3 lastwar_analyze.py --mode season     # Saisonbeitrags-Tabs
python3 lastwar_analyze.py --mode ocr-issues   # OCR-Issues + Corrections-Tab
python3 lastwar_analyze.py --mode sync-corrections  # Corrections aus Sheet -> JSON
```

## Betrieb (Cron)

Zeitzone des Servers: **Europe/Berlin**. Die Capture-Zeiten liegen **kurz vor
dem Spiel-Reset**, damit der abgeschlossene Spieltag erfasst wird (nicht mitten
in der Nacht um 01:00–02:00).

| Was | Wann | Warum |
|-----|------|--------|
| **VS** So 02:55 | Wochenabschluss | Samstag + fehlende Mo–Sa-Tabs **vor** Wochenreset (So 04:00/03:00). Danach nur noch ~20 Ergebnisse. |
| **VS** Di–Sa 02:55 | Tagesabschluss | Spieltag = Vortag → erfasst den fertigen Tag (z. B. Di 02:55 = Montag). Mo 02:55 entfällt (Spieltag Sonntag, kein VS). |
| **Donations** So 03:05 / Di–Sa 03:05 | wie VS | Wochen- bzw. Tageswerte vor Reset |
| **Kills** tägl. 04:10 | nach Reset | kein Wochen-Reset-Problem |
| **Saisonbeiträge** tägl. 04:15 | nach Reset | Saisonale Gesamtrangliste der 4 Kategorien |
| **Analyze** tägl. 04:30 | nach Captures | Sheets aktualisieren |
| **Maintain** tägl. 04:50 | nach Analyze | Archiv, Dashboard, Saisonactivity |

```cron
#@reboot sleep 30 && python3 ~/lastwar/lastwar_pi.py
55 2 * * 0   cd /home/admin/lastwar && python3 lastwar_capture.py --mode vs         >> cron.log 2>&1
5  3 * * 0   cd /home/admin/lastwar && python3 lastwar_capture.py --mode donations  >> cron.log 2>&1
55 2 * * 2-6 cd /home/admin/lastwar && python3 lastwar_capture.py --mode vs         >> cron.log 2>&1
5  3 * * 2-6 cd /home/admin/lastwar && python3 lastwar_capture.py --mode donations  >> cron.log 2>&1
10 4 * * *   cd /home/admin/lastwar && python3 lastwar_capture.py --mode kills      >> cron.log 2>&1
15 4 * * *   cd /home/admin/lastwar && python3 lastwar_capture.py --mode season     >> cron.log 2>&1
30 4 * * *   cd /home/admin/lastwar && python3 lastwar_analyze.py                   >> cron.log 2>&1
50 4 * * *   cd /home/admin/lastwar && python3 lastwar_maintain.py                  >> cron.log 2>&1
# THP Drive: neue DS-THP-KW* prüfen (alle 3 Std.)
20 */3 * * * cd /home/admin/lastwar && python3 lastwar_analyze.py --mode thp       >> cron.log 2>&1
```

Logs landen in `capture.log`, `analyze.log` bzw. `cron.log` im Projekt-Root.

### THP aus Google Drive

Screenshots liegen unter dem freigegebenen Ordner `Screens` als `DS-THP-KW NN`.  
`python3 lastwar_analyze.py --mode thp` prüft auf neue/geänderte KW-Ordner, OCR’t Name + Gesamtkampfkraft und schreibt Spalten `KW N` in den Tab **THP**. Namen werden über *Name Corrections* und `DawN - Base` normalisiert.
