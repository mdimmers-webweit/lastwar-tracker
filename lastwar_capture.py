#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""
lastwar_capture.py
Capture-Management.

Modi:
  --mode kills       Nur Kills
  --mode donations   Nur Spende
  --mode vs          Nur VS (Mo–Sa)
  --mode season      Nur Saisonbeiträge
  --mode presence        Mitglieder Last-Online + Allianzgeschenk
  --mode members-online  Nur Last-Online (8h-Cron)
  --mode pre-dawn        VS + Donations in einer Session (manuell; Cron nutzt Pipelines)
  --mode all             Kills + Donations + VS + Saisonbeiträge (Standard; ohne presence)
"""

import argparse
import sys
import traceback

import src.capture.base as base
from src.capture.base import log, init_refs, file_lock, LOCK_FILE, adb_verbinden, TABLET_IP
from src.notify import alert_adb_failed, alert_capture_failed, test_notify

EXIT_NO_ADB = 2  # Tablet nicht per ADB erreichbar (z. B. nach Reboot WiFi-ADB aus)


PAUSE_FILE = "config/capture_pause_until.txt"


def capture_paused(now=None):
    """Return the pause end if captures are paused (file holds an ISO datetime)."""
    from datetime import datetime
    try:
        raw = open(PAUSE_FILE, encoding="utf-8").read().strip()
    except OSError:
        return None
    try:
        until = datetime.fromisoformat(raw)
    except ValueError:
        log(f"WARNUNG: {PAUSE_FILE} ungültig: {raw!r}")
        return None
    return until if (now or datetime.now()) < until else None


def main() -> int:
    p = argparse.ArgumentParser(description="Last War Capture")
    p.add_argument(
        "--mode",
        choices=[
            "kills",
            "donations",
            "vs",
            "season",
            "presence",
            "members-online",
            "pre-dawn",
            "all",
        ],
        default="all",
    )
    p.add_argument("--debug",   action="store_true")
    p.add_argument("--dry-run", action="store_true")
    p.add_argument("--test-notify", action="store_true",
                   help="Sendet eine Test-Mail und beendet (kein Capture)")
    args = p.parse_args()

    if args.test_notify:
        ok = test_notify()
        return 0 if ok else 1

    paused = capture_paused()
    if paused:
        log(f"Capture pausiert bis {paused.isoformat(timespec='minutes')} – übersprungen ({args.mode})")
        return 0

    base.DEBUG   = args.debug
    base.DRY_RUN = args.dry_run

    adb_ok = False
    try:
        # file_lock: flock + finally (PID wird geleert) – kein stale Hold.
        # Parallel-Jobs → BlockingIOError „Bereits aktiv“ (z. B. season vs kills).
        with file_lock(LOCK_FILE):
            init_refs()

            # Früher ADB-Check: Schlägt die Verbindung fehl, wurde das Tablet
            # vermutlich neu gestartet (Fire OS schaltet ADB-over-WiFi beim Boot
            # ab). Mail-Alert + stderr.
            if not adb_verbinden():
                msg = (
                    "FEHLER: Keine ADB-Verbindung zum Tablet "
                    f"({TABLET_IP}). Wahrscheinlich wurde das Tablet neu gestartet — "
                    "Fire OS deaktiviert dann ADB over WiFi. "
                    "Bitte ADB-WiFi am Tablet wieder aktivieren "
                    "(USB: 'adb tcpip 5555', oder Wireless Debugging in den "
                    "Entwickleroptionen). Capture wurde übersprungen."
                )
                log(msg)
                print(msg, file=sys.stderr)
                alert_adb_failed(TABLET_IP, args.mode)
                return EXIT_NO_ADB

            adb_ok = True

            # Bei --mode all: nur einmal Neustart, alle Modi in einer Session
            first  = True  # erster Modus startet das Spiel neu

            if args.mode in ("kills", "all"):
                from src.capture.kills import capture_kills
                log("=== Capture: Kills ===")
                capture_kills(restart=first)
                first = False

            if args.mode in ("season", "all"):
                from src.capture.season_contributions import capture_season_contributions
                log("=== Capture: Saisonbeiträge ===")
                capture_season_contributions(restart=first)
                first = False

            if args.mode in ("vs", "pre-dawn", "all"):
                from src.capture.vs import capture_vs
                log("=== Capture: VS ===")
                capture_vs(restart=first)
                first = False

            if args.mode in ("donations", "pre-dawn", "all"):
                from src.capture.donations import capture_donations
                log("=== Capture: Donations ===")
                capture_donations(restart=first)
                first = False

            if args.mode == "presence":
                from src.capture.presence import capture_presence
                log("=== Capture: Presence (Last-Online + Geschenke) ===")
                capture_presence(restart=first)
                first = False

            if args.mode == "members-online":
                from src.capture.presence import capture_members_online
                log("=== Capture: Members Online (Last-Online) ===")
                capture_members_online(restart=first)
                first = False

            return 0

    except BlockingIOError:
        log("Bereits aktiv – Abbruch")
        return 1
    except Exception as e:
        log(f"Fehler: {e}")
        log(traceback.format_exc())
        print(f"FEHLER: Last War Capture abgebrochen: {e}", file=sys.stderr)
        alert_capture_failed(args.mode, f"{e}\n\n{traceback.format_exc()}")
        return 1
    finally:
        # stop_game force-stoppt; LASTWAR_NO_RESTART=1 lässt das Spiel laufen
        # (Wettrüsten/Play-Fenster). Nacht-Cron setzt das Env nicht.
        if adb_ok:
            base.stop_game()


if __name__ == "__main__":
    sys.exit(main())
