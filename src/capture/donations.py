#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""src/capture/donations.py — Spende-Ranking erfassen."""

import glob
import json
import os
import time
from datetime import datetime

from PIL import Image

from src.capture.base import (
    CAPTURE_DIR,
    REF_DIR,
    dhash,
    hamming,
    game_date,
    foreground_package,
    PACKAGE,
    spiel_vorbereiten,
    reset_list_to_top,
    capture_screenshots,
    save_manifest,
    tap,
    press_back,
    screenshot_temp,
    log,
)

COORDS_ALLIANCE         = (1116, 1358)
COORDS_STRENGTH_RANKING = (976, 1421)

# Spende-Tab: symmetrisch zu Kills (626,218) in der rechten Drittel-Spalte (HD10-Messung).
COORDS_DONATIONS_TAB = (1000, 218)

# Donation-Tab kann durch UI-Änderungen (z. B. Season-Timer) leicht wandern.
DONATION_TAB_CANDIDATES: list[tuple[int, int]] = [
    COORDS_DONATIONS_TAB,
    (966, 210),
    (1020, 203),
    (932, 192),
    (1060, 197),
    (966, 240),
    (920, 234),
]

MAX_CAPTURE_ATTEMPTS   = 4
DONATIONS_HEADER_FRAC  = 0.20
DONATIONS_HEADER_MAX_DIST = 28
DONATIONS_REF_MIN_WIDTH = 1000
DONATIONS_ORANGE_TAB_MIN = 400

_REF_DONATIONS_HEADER_HASH: int | None = None


def _donations_header_hash(image_path: str) -> int:
    with Image.open(image_path) as img:
        img = img.convert("RGB")
        w, h = img.size
        if h <= 280:
            region = img
        else:
            region = img.crop((0, 0, w, int(h * DONATIONS_HEADER_FRAC)))
        return dhash(region)


def _donations_ref_header_hash() -> int | None:
    global _REF_DONATIONS_HEADER_HASH
    if _REF_DONATIONS_HEADER_HASH is not None:
        return _REF_DONATIONS_HEADER_HASH

    ref_path = os.path.join(REF_DIR, "ref_donations_ranking_top.png")
    fallbacks = [
        ref_path,
        os.path.join(CAPTURE_DIR, "20261019", "staerke_spende_00.png"),
        os.path.join(CAPTURE_DIR, "20260708", "staerke_spende_00.png"),
    ]
    for path in fallbacks:
        if not os.path.exists(path):
            continue
        with Image.open(path) as img:
            if img.size[0] < DONATIONS_REF_MIN_WIDTH:
                log(f"Spende-Ref übersprungen (Breite {img.size[0]}): {path}")
                continue
        _REF_DONATIONS_HEADER_HASH = _donations_header_hash(path)
        return _REF_DONATIONS_HEADER_HASH
    return None


def _ocr_crop(crop: Image.Image, *, latin_only: bool = True) -> str:
    try:
        import pytesseract
        gray = crop.convert("L")
        if gray.width < 120:
            scale = max(2, 120 // max(gray.width, 1))
            gray = gray.resize((gray.width * scale, gray.height * scale))
        config = "--psm 6"
        if latin_only:
            config += " -c tessedit_char_whitelist=ABCDEFGHIJKLMNOPQRSTUVWXYZ. "
        return pytesseract.image_to_string(gray, config=config).strip()
    except Exception:
        return ""


def _donations_orange_tab_active(image_path: str) -> bool:
    """Aktiver Spende-Tab: orange Highlight in der rechten Tab-Spalte."""
    with Image.open(image_path) as img:
        img = img.convert("RGB")
        w, h = img.size
        y0, y1 = int(h * 0.045), int(h * 0.12)
        x0 = int(w * 0.66)
        px = img.load()
        orange = 0
        for y in range(y0, y1):
            for x in range(x0, w):
                r, g, b = px[x, y]
                if r > 200 and 80 < g < 180 and b < 80:
                    orange += 1
        return orange >= DONATIONS_ORANGE_TAB_MIN


def is_donations_ranking_screen(image_path: str) -> bool:
    """True wenn der Spende-Tab der Strength-Ranking-Ansicht aktiv ist."""
    ref = _donations_ref_header_hash()
    if ref is not None:
        dist = hamming(_donations_header_hash(image_path), ref)
        if dist <= DONATIONS_HEADER_MAX_DIST:
            return True
        if dist >= 55:
            return False
        if _donations_orange_tab_active(image_path):
            return True

    return _donations_points_header_visible(image_path)


def _donations_points_header_visible(image_path: str) -> bool:
    with Image.open(image_path) as img:
        img = img.convert("RGB")
        w, h = img.size

        tabs = img.crop((int(w * 0.55), int(h * 0.04), int(w * 0.98), int(h * 0.11)))
        tabs_text = _ocr_crop(tabs, latin_only=False).upper().replace("\n", " ")

        points_hdr = img.crop((int(w * 0.35), int(h * 0.11), w, int(h * 0.18)))
        points_text = _ocr_crop(points_hdr, latin_only=False).upper().replace("\n", " ")

        if "DONATION POINT" in points_text or "DONATION POIN" in points_text:
            return True
        if "SPENDENPUNKT" in points_text or "SPENDENPUNKTE" in points_text:
            return True
        if "DONATION" in points_text and "KILL" not in points_text:
            return True
        if "SPENDE" in points_text and "KILL" not in points_text:
            return True
        if "DONATION" in tabs_text and "KILL" not in points_text:
            return True
        if "SPENDE" in tabs_text and "KILL" not in tabs_text:
            return True

    return False


def _donations_already_done(datum: str) -> bool:
    for path in glob.glob(
        os.path.join(CAPTURE_DIR, "**", "staerke_spende_*.json"), recursive=True,
    ):
        try:
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
        except (OSError, json.JSONDecodeError):
            continue
        if data.get("date") != datum or data.get("ocr_skipped"):
            continue
        if data.get("screens"):
            return True
    return False


def _return_to_ranking_list(max_back: int = 2) -> None:
    for _ in range(max_back):
        if foreground_package() != PACKAGE:
            break
        press_back()
        time.sleep(1.0)


def _open_strength_ranking() -> bool:
    for label, (cx, cy), wait in (
        ("Alliance",         COORDS_ALLIANCE,         3.5),
        ("Strength Ranking", COORDS_STRENGTH_RANKING, 7.0),
    ):
        log(f"→ {label}")
        tap(cx, cy)
        time.sleep(wait)
        if foreground_package() != PACKAGE:
            log(f"Spiel-Crash nach '{label}'")
            return False
    return True


def navigate_to_donations_ranking() -> bool:
    """Öffnet den Spende-Tab und bestätigt den Bildschirm."""
    if not _open_strength_ranking():
        return False

    for idx, (tx, ty) in enumerate(DONATION_TAB_CANDIDATES, start=1):
        log(f"→ Spende-Tab Kandidat {idx}/{len(DONATION_TAB_CANDIDATES)} @ ({tx},{ty})")
        tap(tx, ty)
        time.sleep(2.0)
        if foreground_package() != PACKAGE:
            log("Spiel-Crash nach Spende-Tab")
            return False

        check = screenshot_temp("donations_ranking_check")
        if is_donations_ranking_screen(check):
            log("Spende-Ranking-Bildschirm bestätigt ✓")
            return True

        log("Falscher Tab/Bildschirm – nächster Spende-Tab-Kandidat")

    log("FEHLER: Spende-Ranking konnte nicht geöffnet werden")
    _return_to_ranking_list()
    return False


def capture_donations(restart: bool = True) -> str:
    """Erfasst das Spende-Ranking. Wie bei Kills stürzt das Spiel auf schwachen
    Geräten beim Öffnen der Ranking-Liste gelegentlich nativ ab. Deshalb pro
    Versuch den Spielprozess prüfen und bei Crash neu starten."""
    datum = game_date()
    if _donations_already_done(datum):
        log(f"Spende für {datum} bereits erfasst ✓")
        return ""

    for attempt in range(1, MAX_CAPTURE_ATTEMPTS + 1):
        force = restart or attempt > 1
        if not spiel_vorbereiten(force_restart=force):
            raise RuntimeError("Spiel konnte nicht vorbereitet werden")

        log(f"Spende-Capture Versuch {attempt}/{MAX_CAPTURE_ATTEMPTS} (Datum {datum})")

        if not navigate_to_donations_ranking():
            log("Spende-Navigation fehlgeschlagen – neuer Versuch")
            continue

        pre_check = screenshot_temp("donations_pre_capture")
        if not is_donations_ranking_screen(pre_check):
            log("Spende-Tab nicht bestätigt vor Capture – neuer Versuch")
            continue

        reset_list_to_top("Spende")
        shots = capture_screenshots("staerke_spende")

        if not shots or not is_donations_ranking_screen(shots[0]):
            log("Spende-Capture: erster Screen ist kein Spende-Ranking – verworfen")
            continue

        if foreground_package() != PACKAGE:
            log("Spiel nicht mehr im Vordergrund (Crash) während Capture – neuer Versuch")
            continue

        return save_manifest({
            "type":        "ranking",
            "workflow":    "staerke_spende",
            "name":        "Spende",
            "date":        datum,
            "captured_at": datetime.now().isoformat(),
            "screens":     shots,
            "ocr_done":    False,
        }, "staerke_spende")

    raise RuntimeError(
        f"Spende-Capture nach {MAX_CAPTURE_ATTEMPTS} Versuchen fehlgeschlagen "
        "(Navigation/Spende-Erkennung oder Spiel-Crash)")
