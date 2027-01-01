# Übergabe: Stand der Arbeit am Last War Tracker (14.12.2026)

## Sitzung 13.12. abends bis 14.12. morgens (Windows-PC)
- **Kartenplan** live auf https://lastwar-dawn-important-links.pages.dev/kartenplan/ (Deutsch) und `/kartenplan/en/` (Englisch), Tab „Kartenplan“ im Dashboard. Quelle: `dawn-dashboard/kartenplan/index.html` und `en/index.html` (beide Fassungen inhaltlich gleich halten). Deploy: auf dem Pi `bash scripts/git_autopull.sh && bash scripts/deploy_dawn_dashboard.sh`, dann mit curl prüfen.
- **Stand des Plans:** zwei Wege, Entscheidung Mo 14.12. 23 Uhr (PNRs Bank-Kampfstunde), je nachdem wie PNR aus dem Kampf gegen MERY kommt.
  - Weg Nord: Mo PNR-Banken (499/299)+(599/299) → Mi ab 15:05 herrenlose Lv. 8 (649/249) + R4D (749/49). 6,5 Mio., schwer zu halten.
  - Weg Ost (empfohlen): Mo nichts → Mi 07–08 Gece-Banken (799/20)+(899/20) → Mi ca. 14 Uhr R4D-Außenposten (949/49) mit #1564 → ab 15 Uhr R4D (749/49)+(849/49). 6,3 Mio. (+0,1 je Posten).
  - Rückzugsplan und Fristen (21.12. Aufgabe-Sperre, 23.12. letzte Postenschlacht, 26.12. letzter Kriegstag, 28.12. Abrechnung) stehen auf der Seite.
- **Geprüfte Spielfakten:** Städte/Posten liegen auf den Ecken zwischen vier Banken und berühren nur diese vier Banken. Außenposten-Schlacht **mittwochs** 11 Uhr Serverzeit ≈ 14 Uhr bei uns, angreifen nur mit Land am Posten. Ein Posten von #1564 gilt für alle #1564-Allianzen als Verbindung. Kampfstunden: PNR-Banken 23–24 (live), MERY 07–08 (live), R4D 23, Gece sehr wahrscheinlich 07–08 (aus Schutzende abgeleitet). Mdnt-Posten (949/449) für #1564 nicht angreifbar.
- **Nutzerregeln zur Karte:** #1564 nie angreifen (LGBV, PYRA, RB33 …). PNR, XFXM, MERY tabu. Mdnt „knapp“. Ziel 8/8 Städte, 12/12 Banken, besser als Platz 15. DawN zuerst, dann #1564.
- **Karten-Werkzeuge im Repo:** `scripts/map/map_scan.py` springt Felder in #8189 an, speichert Screenshots nach `results/map_scan/` und baut `labels.png` mit Besitzer, Stufe und Timer (`--restart` startet vorher das Spiel). `scripts/map/tablet.py` für einzelne Taps und Screenshots. Aufruf auf dem Pi aus `~/lastwar`. Dialoge „anderes Gerät“ und „Spiel verlassen?“ nie bestätigen. Tablet nur nutzen, wenn der Nutzer nicht spielt.
- Chat dieser Sitzung als Export auf dem Pi: `~/lastwar/handoff/session-export-20261214.zip`.

## Sitzung 13.12.2026 nachmittags (Windows-PC)
- Season: Ränge 1–4 und weitere fehlten, weil die OCR die Rang-Medaillen als Müll vor `[DawN]` liest („Be [DawN] mandarin“) und das Spiel lange Namen kürzt („DesertSnip“). Fix in `src/analyze/season_contributions.py` (Tag samt Präfix entfernen, gekürzte Namen per eindeutigem Präfix ab 8 Zeichen). Gegenprobe an den Daten vom 12.12.: +9 bis +11 Mitglieder je Kategorie, keiner verloren. Commit 0d8f1d6.
- Season: Umbau auf die drei Season-5-Kategorien erledigt (Crystal Gold / Conquest / Kills, Gewichte 40/30/30). Capture prüft den aktiven Tab per Orange-Erkennung; alte `season_support`-Ergebnisse zählen als Crystal Gold; Sheet-Tab `Season - Mutual Assistance` wird in `Season - Crystal Gold` umbenannt; `Season - Clean Up` wird nicht mehr beschrieben (alte Doppel-Daten, kann gelöscht werden). Live-Tap-Test noch offen (Testlauf scheiterte an nicht gescrolltem Allianzmenü, das fälschlich als Offseason galt – jetzt erst nach zwei Blicken). Auffällig: OCR-Ausreißer wie 123456338610 in Season-Ergebnissen verzerren das Maximum.
- ADB: `scripts/adb_ensure.py --check` warnt einmal am Tag, wenn ADB nur über WLAN läuft (Status in `results/adb_wifi_only_warned.txt`), und meldet bei erreichbarem Tablet mit geschlossenem Port gezielt „WLAN-Debugging einschalten“.
- Push vom Windows-PC: Am 13.12. nachmittags fehlte die GitHub-Anmeldung (damals Umweg über eine Kopie auf dem Pi). Laut Nutzer am 13.12. eingerichtet, Push vom Windows-PC geht.
- Kartenplan (ohne #1564-Ziele: wir greifen den eigenen Server nicht an; tabu PNR, XFXM, MERY) liegt als Tab „Kartenplan“ im Dashboard (`dawn-dashboard/kartenplan/`, deployt über `deploy_dawn_dashboard.sh`).
- Claude-Artifact-Kopie des Kartenplans (Stand 13.12. nachts, nicht mehr aktuell): https://claude.ai/artifact/VsBQN5qafcdZipZCNAWQ1Z. Fire OS erlaubt kein Pinch-Zoom per ADB; Navigation über Koordinatensuche.

Für jede neue Claude-Sitzung, egal auf welchem Rechner: zuerst selbst `git pull` auf Branch `cursor/season-activity-kpi`, dann diese Datei und `CLAUDE.md` lesen. Der Nutzer will dafür nichts von Hand im Ordner machen: Claude erledigt Pull, Prüfung des Pi-Zugangs (`ssh lastwar-pi`) und Push selbst und meldet nur, was nicht geht.
Alle Skripte gehören ins Repo, nie nach `/tmp` auf dem Pi.
Die bisherigen Chats liegen nur auf dem Pi als Export in `~/lastwar/handoff/` (`session-export-20261213.zip` vom Mac, `session-export-20261214.zip` vom Windows-PC; Transkripte als JSONL).

## Neuer Rechner (Windows): Zugriff auf den Pi einrichten

Voraussetzung: Rechner ist im Heimnetz (Pi: 192.168.178.119), Git und OpenSSH sind installiert (OpenSSH ist in Windows 10/11 enthalten; Git: git-scm.com).

In PowerShell:

```
git clone -b cursor/season-activity-kpi https://github.com/mdimmers-webweit/lastwar-tracker.git lastwar
cd lastwar
powershell -ExecutionPolicy Bypass -File .\ops\workstation\setup.ps1
```

Das Skript holt den Key aus dem privaten Repo `mdimmers-webweit/lastwar-secrets` (braucht Git und GitHub-Anmeldung), kopiert ihn nach `%USERPROFILE%\.ssh`, setzt die Dateirechte, trägt `Host lastwar-pi` in `%USERPROFILE%\.ssh\config` ein und testet die Verbindung („Pi erreichbar“).
Danach: Claude Code im Ordner `lastwar` starten. Zugriff auf den Pi per `ssh lastwar-pi`.
Mac/Linux: `bash ops/workstation/setup.sh`.

## Arbeitsablauf
- GitHub ist die gemeinsame Basis: Branch `cursor/season-activity-kpi` (Repo öffentlich).
- Der Pi holt neue Commits alle 10 Minuten selbst (`scripts/git_autopull.sh`, nur Fast-Forward, überspringt bei lokalen Änderungen).
- Code-Änderungen: auf dem Arbeitsrechner ändern, committen, pushen. Nicht direkt auf dem Pi editieren.
- Am Ende jeder Arbeitssitzung diese Datei aktualisieren und pushen.

## Regeln des Nutzers
- Keine Remote Control, niemals. Kein Claude auf dem Pi.
- PNR-Banken: erlaubt, wenn PNR mit MERY gebunden ist oder werden könnte; immer mit Ausweichplan, falls PNR aufmerksam wird (Führung, 14.12.).
- DawN-Seiten (Kartenplan, Strategie) immer Deutsch UND Englisch gleichzeitig veröffentlichen.
- SSH-Key liegt seit 14.12. im privaten Repo `mdimmers-webweit/lastwar-secrets`, nicht mehr im öffentlichen. Das Tracker-Repo bleibt öffentlich (Nutzerentscheidung). Kein neuer Key ohne Auftrag.
- Erst prüfen, dann behaupten. Vermutungen als Vermutung kennzeichnen.
- `DawN - Base`: nie neu aufbauen, nur Active pflegen und neue anhängen; keine Spalten rechts von C.
- Secrets (`config/api_key.txt`, `config/google_service_account.json`, `config/notify.json`) nicht anfassen, nicht committen (gitignored).
- Captures starten das Spiel neu und können die Sitzung des Nutzers unterbrechen: auf Wunsch pausieren über `config/capture_pause_until.txt` (ISO-Zeit, z. B. `2026-12-14T03:00`).

## Zusammenfassung: Was seit 28.11.2026 passiert ist

### Daten und Auswertung
- Fehlende Mitglieder: Namenserkennung und Base-Pflege repariert, Base um rund 50 Mitglieder ergänzt. Name Corrections (Sheet ist die Quelle): u. a. Fé10, ßKATERINA ß, ClønE, NocBerserk, FaulerGrummelkopf (vorher MDMZ-Varianten).
- Abwesenheit: wird jetzt als Episode gezählt, nicht pro Capture. Mitglieder, die das Spiel ganz unten ausblendet, bekommen eine Untergrenze. Unplausible Werte werden verworfen.
- Kills: kumulative Werte werden pro Tag monoton gewählt (keine falschen Maxima mehr).
- Season: Erfassung findet die Menükachel auch in der deutschen Oberfläche und läuft täglich bis zum Listenende. Offen: Rang 1 bis 4 fehlen in drei der vier Kategorien.
- Health-Check (`scripts/health_check.py`): meldet nach jedem Cron-Lauf, wenn Daten fehlen. R4 und die in `config/health.json` gelisteten sind ausgenommen.
- Mitglieder: Heinsel, Paladino, Knives, Buckioio und CANONDA auf inaktiv. EXPERT1 neu. R4 werden nicht ausgewertet.
- CANONDA: rausgeworfen wegen geringer Season-Beteiligung (1,94 Mio., Median 4,86 Mio., nur Mutual Assistance), schwächster VS-Schnitt, kein Kill seit 22.10.

### Tablet und Pi
- Tablet (Fire HD 10, KFTUWI) nutzt eine zufällige WLAN-MAC, daher wechselt die IP (.98, .167, .151, .167). Feste IP in der Fritzbox hält nicht.
- Der Pi sucht das Tablet selbst, wenn die IP nicht mehr stimmt (mDNS, dann Scan auf Port 5555, Erkennung am Modell) und merkt sich die IP in `config/tablet_ip.txt`. Am 13.12. hat das gegriffen.
- Lücke: Nach einem Tablet-Neustart ist Port 5555 zu; dann WLAN-Debugging am Tablet von Hand einschalten.
- USB über den StarTech-Hub funktioniert nicht (Kernel-Fehler -71, Hub wird nicht erkannt), zuletzt ging USB am 04.08.2026. Die ADB-Prüfung warnt nicht, wenn nur USB fehlt.
- Der Pi ist am 01.12. nicht abgestürzt (Log lief durch), er war nur im Netz nicht erreichbar; Ursache unbekannt. Das Systemlog bleibt seitdem über Neustarts erhalten (`/etc/systemd/journald.conf.d/50-persistent.conf`).
- SSH: eigener Key ohne Passphrase, liegt im privaten Repo `lastwar-secrets` (`ssh/`).

## Offene Punkte
1. Season: Live-Test am 13.12. 22:43 bestanden (Kachel, Ranking, alle drei Tabs). Fixes: Swipe startet bei y=1250 statt 1538 (Event-Banner „Allianzstern“ schluckte den Swipe), Kachel-OCR liest den Textstreifen rechts vom Icon (psm 7). Karten-Scan jetzt `scripts/map/map_scan.py`.
2. USB-Verbindung über den Hub (Hardware: Hub oder Kabel Hub–Pi).
3. Tablet nach Neustart: Meldung ist gebaut, das Einschalten von WLAN-Debugging bleibt Handarbeit.
5. Branch `cursor/season-activity-kpi` ist nicht in `main` gemergt.
6. Kartenplan: Mo 14.12. 23 Uhr PNR-Banken ansehen und Weg Nord/Ost festlegen; Mi 07 Uhr prüfen, ob Gece-Banken wirklich angreifbar sind. Kartenplan ist seit 14.12. eine Seite mit Tabs: /kartenplan/ (Englisch, Standard) und /kartenplan/de/; alte /en/ und /strategie/ leiten um; im Spiel geprüft: Abrechnung = Stand am Ende (28.12. ca. 03 Uhr), Stufe 3 auch über 1 eigenen Außenposten + 4,0 Mio., unsere Städte angreifbar Mi/Sa ab ca. 15 Uhr. Karte zeigt seit 14.12. beide Wege (Umschalter, Standard Weg Ost), Tagesablauf für beide Wege.

## Tests
`python3 -m unittest discover -s tests -t .` (46 grün am 13.12. nachmittags).

- Stärke (Führung, 14.12.): zu stark für DawN sind MERY, PNR, Ma5H, XFXM, Mdnt; PYRA (#1564) zu stark, aber verbündet. Gece, R4D und SuNy sind schaffbar; im Notfall auch LGBV und die übrigen #1564-Allianzen (nur Stärke, Angriffsverbot auf #1564 bleibt). Pläne nie auf zu starke Allianzen bauen; PNR nur nach PNR-Regel und immer mit Verlust-Szenario.

## Season-5-Belohnungen (28.12.2026)
- Entscheidung Führung: R5 DiViNE10; Taktiker Heelraiser, Sosiskaa, Deaths Brother, Lana 67; Rest nach Score OHNE R4/R5-Bonus und OHNE Spenden (Spenden zählen für Season-Belohnungen nie) (15 Kern, 30 Elite, 50 Geschätzt). Listen: `dawn-dashboard/data/season5_rewards.csv` (EN) und `season5_rewards_de.csv`.
- Gewichtung (Führung, 28.12.): Season 63 % (Kristallgold 40/Eroberung 30/Kills 30), Kill-Zuwachs KW51→52 27 %, VS 10 % nach echter Leistung statt Tagesziel (VS hat eigene Belohnung über 2 Züge). mandarin gesetzt als Kern.
- Behoben (1b52b15): Season-OCR, überschriebene Result-Dateien, Kill-Zuwachs ohne Vorwert, Namen CløиË und ӨKATERINA Ө, Omori-Doppel inaktiv, tägliche Werteprüfung in src/health.py.
- Rang 1 der Season-Listen vom 26.12. war abgeschnitten (Kristallgold/Eroberung vermutlich mandarin, Kills Deaths Brother); Werte geschätzt, Einfluss auf Kern getestet: keiner.
- Zeitplan (Führung, verbindlich, 01.01.2027 bestätigt): Capture VOR dem Reset NUR in der Nacht Samstag auf Sonntag (cron_sunday_prereset.sh). An allen anderen Tagen NACH dem Reset (05:00). Nie ohne Auftrag ändern.
- Regel (Führung, 28.12.): Belohnungs-/Ranglisten IMMER mit Berechnung ausgeben (im Chat kompakt: Namen je Paket mit Score + Formel, keine langen Tabellen; Teilpunkte + Rohwerte in der CSV), Namen wie im Spiel.

## Offen: Tracker darf die Führung nie aus dem Spiel werfen (01.01.2027)
- Captures sind gesperrt (`config/capture_pause_until.txt`, nur auf dem Pi), bis die Lösung steht oder die Führung einen Lauf ausdrücklich freigibt. Dann Sperre kurz aufheben, Lauf machen, Sperre wieder setzen.
- Vereinbart, kommt später: iPhone-Kurzbefehle melden "Last War geöffnet/geschlossen" per ntfy (Automation richtet die Führung selbst ein, Anleitung liefern). Start nur 15 Min nach "geschlossen", Abbruch bei Anmeldung, Nachholen in Stücken. Tablet-Dialog "anderes Gerät aktiv" ohne Meldung: nicht starten, Nachricht schicken.
- Fehler, noch NICHT behoben: bei Übernahme tippt der Tracker "Bestätigen" bzw. startet neu (base.py, vs.py, bis 12 Versuche) und wirft damit wieder raus. Vor Aufheben der Sperre ausbauen.
- Verworfen: Ping aufs iPhone (Mobilfunk), feste Uhrzeiten, zweiter Account (kostet einen der 100 Plätze).
