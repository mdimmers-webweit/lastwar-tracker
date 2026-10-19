#!/usr/bin/env python3
"""One-shot catch-up: season + vs + donations without default hard restart."""

from __future__ import annotations

import sys
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import src.capture.base as base
from src.capture.base import file_lock, init_refs, log, LOCK_FILE, adb_verbinden, TABLET_IP
from src.capture.donations import capture_donations
from src.capture.season_contributions import capture_season_contributions
from src.capture.vs import capture_vs


def main() -> int:
    try:
        with file_lock(LOCK_FILE):
            init_refs()
            if not adb_verbinden():
                log(f"FEHLER: keine ADB ({TABLET_IP})")
                return 2

            # Kein force-stop: City/Start weiterverwenden.
            log("=== Catch-up: Saisonbeiträge (restart=False) ===")
            season = capture_season_contributions(restart=False)
            log(f"Season manifests: {season}")

            log("=== Catch-up: VS (restart=False) ===")
            vs = capture_vs(restart=False)
            log(f"VS manifests: {vs}")

            log("=== Catch-up: Donations (restart=False) ===")
            don = capture_donations(restart=False)
            log(f"Donations manifest: {don}")

            log("CATCHUP_CAPTURE_DONE")
            return 0
    except BlockingIOError:
        log("Bereits aktiv – Abbruch")
        return 1
    except Exception as e:
        log(f"Fehler: {e}")
        log(traceback.format_exc())
        return 1
    finally:
        # Spiel laufen lassen – kein stop_game/force-stop nach Catch-up.
        pass


if __name__ == "__main__":
    raise SystemExit(main())
