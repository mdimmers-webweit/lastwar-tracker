#!/usr/bin/env python3
"""Exclusive catch-up with OCR Season button + Alliance-Duel VS. No force-stop on attempt 1."""

from __future__ import annotations

import fcntl
import os
import sys
import time
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import pytesseract
from PIL import Image

from src.capture.base import (
    PACKAGE,
    adb_verbinden,
    foreground_package,
    init_refs,
    log,
    press_back,
    screenshot_temp,
    spiel_vorbereiten,
    swipe,
    tap,
)
from src.capture.donations import capture_donations
import src.capture.donations as donmod
import src.capture.season_contributions as sc
from src.capture.season_contributions import capture_season_contributions
import src.capture.vs as vsmod
from src.capture.vs import capture_vs

LOCK = ROOT / "capture.lock"

# Catch-up: max 2 attempts (attempt 2 may force-restart once if stuck)
sc.MAX_CAPTURE_ATTEMPTS = 2
vsmod.MAX_CAPTURE_ATTEMPTS = 2
donmod.MAX_CAPTURE_ATTEMPTS = 2


def back_out(n: int = 5) -> None:
    for _ in range(n):
        if foreground_package() != PACKAGE:
            break
        press_back()
        time.sleep(0.9)


def ocr_patch_season_coords() -> bool:
    """Find Season Contributions in Alliance menu and patch module coords + scroll."""
    tap(*sc.COORDS_ALLIANCE)
    time.sleep(3.5)
    if foreground_package() != PACKAGE:
        log("OCR: Spiel weg nach Alliance")
        return False

    found: tuple[int, int] | None = None
    found_at_scroll = 0
    for scroll in range(5):
        shot = screenshot_temp(f"season_ocr_sc{scroll}")
        im = Image.open(shot).convert("RGB")
        data = pytesseract.image_to_data(im, output_type=pytesseract.Output.DICT)
        hits = []
        for i, t in enumerate(data["text"]):
            if not t.strip():
                continue
            cx = data["left"][i] + data["width"][i] // 2
            cy = data["top"][i] + data["height"][i] // 2
            low = t.lower()
            if any(k in low for k in ("season", "contrib", "strength", "skill", "milestone")):
                hits.append((t, cx, cy))
            if "contrib" in low:
                found = (cx, max(180, cy - 40))
                found_at_scroll = scroll
                break
        log(f"OCR scroll{scroll} hits={hits}")
        if found:
            break
        for t, cx, cy in hits:
            if "season" in t.lower() and cx > 300 and cy > 450:
                found = (cx, max(180, cy - 40))
                found_at_scroll = scroll
        if found and scroll >= 1:
            break
        swipe(300, 820, 300, 280, 550)
        time.sleep(1.6)

    back_out(4)
    if not found:
        log("OCR: Season Contributions nicht gefunden")
        return False

    sc.COORDS_SEASON_CONTRIBUTIONS = found
    n = max(1, found_at_scroll)

    def _scroll_to_found() -> None:
        for _ in range(n):
            swipe(300, 820, 300, 280, 550)
            time.sleep(1.5)

    sc._scroll_alliance_menu_to_season = _scroll_to_found

    def _open_once() -> bool:
        if not sc._open_alliance_menu():
            return False
        sc._scroll_alliance_menu_to_season()
        log(f"→ Season Contributions OCR @ {sc.COORDS_SEASON_CONTRIBUTIONS}")
        tap(*sc.COORDS_SEASON_CONTRIBUTIONS)
        time.sleep(4.0)
        if foreground_package() != PACKAGE:
            return False
        log("→ Season Total Ranking")
        tap(*sc.COORDS_SEASON_TOTAL_TAB)
        time.sleep(2.0)
        if foreground_package() != PACKAGE:
            return False
        check = screenshot_temp("season_screen_check")
        if sc.is_season_ranking_screen(check):
            log("Saisonbeitrags-Ranking bestätigt ✓")
            return True
        log("FEHLER: Saisonbeitrags-Ranking nicht erkannt")
        sc._return_to_city()
        return False

    sc._open_season_contributions = _open_once
    log(f"OCR: COORDS_SEASON_CONTRIBUTIONS := {found} after {n} scrolls")
    return True


def main() -> int:
    fd = os.open(LOCK, os.O_CREAT | os.O_RDWR)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        log("Capture-Lock belegt – Abbruch")
        return 1

    try:
        init_refs()
        if not adb_verbinden():
            return 2

        if not spiel_vorbereiten(force_restart=False):
            raise RuntimeError("Spiel nicht vorbereitet (ohne force-stop)")

        log("=== OCR Season Contributions ===")
        ocr_patch_season_coords()

        log("=== Catch-up Season ===")
        season = capture_season_contributions(restart=False)
        log(f"Season manifests: {season}")

        log("=== Catch-up VS ===")
        vs = capture_vs(restart=False)
        log(f"VS manifests: {vs}")

        log("=== Catch-up Donations ===")
        don = capture_donations(restart=False)
        log(f"Donations: {don}")

        log("CATCHUP_CAPTURE_DONE")
        return 0
    except Exception as e:
        log(f"Fehler: {e}")
        log(traceback.format_exc())
        return 1
    finally:
        fcntl.flock(fd, fcntl.LOCK_UN)
        os.close(fd)


if __name__ == "__main__":
    raise SystemExit(main())
