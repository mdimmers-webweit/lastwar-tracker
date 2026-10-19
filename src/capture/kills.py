#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""src/capture/kills.py — Kills-Ranking erfassen."""

import time
from datetime import datetime
from src.capture.base import (
    game_date, foreground_package, PACKAGE,
    spiel_vorbereiten, reset_list_to_top,
    capture_screenshots, save_manifest, tap, log,
)

COORDS_ALLIANCE          = (1116, 1358)
COORDS_STRENGTH_RANKING  = (976, 1421)
COORDS_KILLS_TAB         = (626, 218)

MAX_CAPTURE_ATTEMPTS = 4


def capture_kills(restart: bool = True) -> str:
    """Erfasst das Kills-Ranking. Das Spiel stürzt auf schwachen Geräten beim
    Öffnen der Ranking-Liste gelegentlich nativ ab (FORTIFY/destroyed mutex).
    Deshalb pro Versuch den Spielprozess prüfen und bei Crash neu starten."""
    for attempt in range(1, MAX_CAPTURE_ATTEMPTS + 1):
        force = restart or attempt > 1
        if not spiel_vorbereiten(force_restart=force):
            raise RuntimeError("Spiel konnte nicht vorbereitet werden")

        log(f"Kills-Capture Versuch {attempt}/{MAX_CAPTURE_ATTEMPTS}")

        # Navigation: nach JEDEM Tap prüfen, ob das Spiel noch vorn ist.
        # Sonst landet ein Folge-Tap auf einer Launcher-App (z. B. Dateien/Dokumente).
        nav_steps = [
            ("Alliance",         COORDS_ALLIANCE,         3.5),
            ("Strength Ranking", COORDS_STRENGTH_RANKING, 7.0),
            ("Kills Tab",        COORDS_KILLS_TAB,        4.0),
        ]
        crashed = False
        for label, (cx, cy), wait in nav_steps:
            log(f"→ {label}")
            tap(cx, cy)
            time.sleep(wait)
            if foreground_package() != PACKAGE:
                log(f"Spiel-Crash nach '{label}' – Navigation abgebrochen, neuer Versuch")
                crashed = True
                break
        if crashed:
            continue

        reset_list_to_top("Kills")
        shots = capture_screenshots("staerke_kills")

        if foreground_package() != PACKAGE:
            log("Spiel nicht mehr im Vordergrund (Crash) während Capture – neuer Versuch")
            continue

        return save_manifest({
            "type":        "ranking",
            "workflow":    "staerke_kills",
            "name":        "Kills",
            "date":        game_date(),
            "captured_at": datetime.now().isoformat(),
            "screens":     shots,
            "ocr_done":    False,
        }, "staerke_kills")

    raise RuntimeError(
        f"Kills-Capture nach {MAX_CAPTURE_ATTEMPTS} Versuchen fehlgeschlagen (Spiel-Crash)")
