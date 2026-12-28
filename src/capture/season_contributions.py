#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""src/capture/season_contributions.py — Saisonbeitrags-Ranglisten erfassen."""

import glob
import json
import os
import time
from datetime import datetime

import pytesseract
from PIL import Image, ImageOps

from src.capture.base import (
    CAPTURE_DIR,
    PACKAGE,
    foreground_package,
    game_date,
    log,
    press_back,
    reset_list_to_top,
    save_manifest,
    screenshot_temp,
    spiel_vorbereiten,
    swipe,
    tap,
    capture_screenshots,
)

COORDS_ALLIANCE = (1116, 1358)
COORDS_SEASON_TOTAL_TAB = (792, 274)

# Season 5 UI (since 2026-11-28): three tabs across the full width –
# Kristallgold | Eroberung | Kills. The old four-tab taps hit Eroberung twice.
SEASON_CATEGORIES = [
    {
        "key": "crystal",
        "sheet": "Season - Crystal Gold",
        "name": "Crystal Gold",
        "tab_index": 0,
        "ui_candidates": ((200, 193), (230, 193), (170, 193)),
        "manifest_prefix": "season_crystal",
    },
    {
        "key": "conquest",
        "sheet": "Season - Conquest",
        "name": "Conquest",
        "tab_index": 1,
        "ui_candidates": ((600, 193), (630, 193), (570, 193)),
        "manifest_prefix": "season_conquest",
    },
    {
        "key": "defeat",
        "sheet": "Season - Defeat",
        "name": "Kills",
        "tab_index": 2,
        "ui_candidates": ((1000, 193), (1030, 193), (970, 193)),
        "manifest_prefix": "season_defeat",
    },
]

# Highlighted (orange) category tab, measured 2026-12-13 on 1200x1920:
# active third >= 1300 sampled orange pixels, the others < 20.
CATEGORY_TAB_Y = (150, 240)
CATEGORY_TAB_ACTIVE_MIN = 600


def active_category_tab(img: Image.Image) -> int | None:
    """Index (0-2) of the highlighted category tab, None if unclear."""
    w = img.width
    counts = []
    for i in range(3):
        x0, x1 = w * i // 3, w * (i + 1) // 3
        c = 0
        for x in range(x0, x1, 4):
            for y in range(CATEGORY_TAB_Y[0], CATEGORY_TAB_Y[1], 4):
                r, g, b = img.getpixel((x, y))[:3]
                if r > 200 and 100 < g < 190 and b < 80:
                    c += 1
        counts.append(c)
    best = max(range(3), key=lambda i: counts[i])
    if counts[best] < CATEGORY_TAB_ACTIVE_MIN:
        return None
    if sorted(counts)[1] * 3 > counts[best]:
        return None
    return best


MAX_CAPTURE_ATTEMPTS = 4
SEASON_TOP_ORANGE_MIN = 2500
SEASON_WHITE_TAB_MIN = 3500


def _season_already_done(prefix: str, datum: str) -> bool:
    for path in glob.glob(os.path.join(CAPTURE_DIR, "**", f"{prefix}_*.json"), recursive=True):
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


# 30 screens ended mid-list on 2026-11-28 (ranks below ~70 missing); the list
# end is detected by dhash, this is only the safety cap.
SEASON_MAX_SHOTS = 80
# Season list bounces at its end (screens alternate): equal to the screen two
# steps back = end. Measured 2026-11-28: <=15 at the end, >=18 before.
SEASON_BOUNCE_THRESHOLD = 16


RANK2_BLUE = (199, 209, 255)


def rank1_visible(img: Image.Image) -> bool:
    """First list card fully visible? Measured on 31 real captures (1200x1920):
    the blue rank-2 card starts at y>=612 if rank 1 is visible, at y<=468 if
    rank 1 is cut off by the header."""
    w, h = img.size
    x = int(w * 112 / 1200)
    for y in range(int(h * 396 / 1920), int(h * 540 / 1920), 4):
        px = img.getpixel((x, y))[:3]
        if all(abs(a - b) < 14 for a, b in zip(px, RANK2_BLUE)):
            return False
    return True


def _settle_at_top() -> None:
    """Slow downward drags without fling: the fast reset left rank 1 half
    hidden under the sticky header (first capture started at rank 2/5)."""
    for _ in range(5):
        swipe(600, 700, 600, 1500, 900)
        time.sleep(0.8)
        with Image.open(screenshot_temp("season_top_check")) as img:
            if rank1_visible(img.convert("RGB")):
                return
    log("WARNUNG: Rang 1 der Saisonliste ist nicht vollständig sichtbar")


def _return_to_city(max_back: int = 5) -> None:
    for _ in range(max_back):
        if foreground_package() != PACKAGE:
            break
        press_back()
        time.sleep(1.0)


def _top_orange_count(img: Image.Image) -> int:
    w, h = img.size
    crop = img.crop((0, int(h * 0.07), w, int(h * 0.14))).convert("RGB")
    count = 0
    for r, g, b in crop.getdata():
        if r > 180 and 70 < g < 170 and b < 90:
            count += 1
    return count


def _white_subtab_count(img: Image.Image) -> int:
    w, h = img.size
    crop = img.crop((int(w * 0.54), int(h * 0.11), int(w * 0.82), int(h * 0.20))).convert("L")
    return sum(1 for px in crop.getdata() if px > 220)


def is_season_ranking_screen(image_path: str) -> bool:
    with Image.open(image_path) as img:
        img = img.convert("RGB")
        return (
            _top_orange_count(img) >= SEASON_TOP_ORANGE_MIN
            and _white_subtab_count(img) >= SEASON_WHITE_TAB_MIN
        )


def _open_alliance_menu() -> bool:
    log("→ Alliance")
    tap(*COORDS_ALLIANCE)
    time.sleep(3.5)
    return foreground_package() == PACKAGE


def _scroll_alliance_menu_to_season() -> None:
    # Nach UI 1.0.334 liegen Season Contributions weiter unten (unter Official Skill).
    # Ein Swipe reicht oft nicht – dann trifft der Tap Strength Ranking.
    # Start the swipe on the tile grid, not lower down: event banners such as
    # "Allianzstern" sit at y≈1500–1680 and swallow a swipe started there
    # (2026-12-13: menu did not move; checked live that y=1250 scrolls).
    swipe(600, 1250, 600, 400, 550)
    time.sleep(1.5)
    swipe(600, 1250, 600, 450, 500)
    time.sleep(2.0)


# Menu tiles (Fire HD 10, 1200x1920): two columns; highlighted tiles are orange.
# Full-screen Tesseract misses white-on-orange text, so tiles are located by
# colour and their label is OCR'd from a crop (works for DE and EN UI).
MENU_TILE_COLUMNS = ((110, 590), (612, 1090))
MENU_SCAN_Y = (850, 1700)
MENU_TILE_MIN_HEIGHT = 80
SEASON_TILE_WORDS = ("saisonbeitr", "season contrib", "contribution")
ALLIANCE_MENU_MARKERS = (
    "allianz", "mitglieder", "einstellungen", "verlauf",   # DE
    "alliance", "members", "settings", "strength",          # EN
)


def _is_tile_orange(rgb: tuple[int, int, int]) -> bool:
    r, g, b = rgb
    return r > 235 and 170 < g < 220 and 60 < b < 140


def _orange_tiles(img: Image.Image) -> list[tuple[int, int, int, int]]:
    """Bounding boxes (x0, y0, x1, y1) of orange menu tiles."""
    tiles = []
    for x0, x1 in MENU_TILE_COLUMNS:
        probe_x = x0 + 30  # left edge of the tile, left of icon and label
        start = None
        for y in range(MENU_SCAN_Y[0], MENU_SCAN_Y[1]):
            orange = _is_tile_orange(img.getpixel((probe_x, y)))
            if orange and start is None:
                start = y
            elif not orange and start is not None:
                if y - start >= MENU_TILE_MIN_HEIGHT:
                    tiles.append((x0, start, x1, y))
                start = None
    return tiles


def _tile_label(img: Image.Image, box: tuple[int, int, int, int]) -> str:
    """OCR text of a menu tile.

    Reads the label strip right of the icon as one line (white text made dark)
    and, as a fallback, the whole inverted tile. On 2026-12-13 the whole-tile
    read returned nothing for "Saisonbeiträge"; the label strip read it.
    """
    x0, y0, x1, y1 = box
    texts = []
    try:
        strip = img.crop((x0 + 110, y0 + 10, x1 - 10, y1 - 10)).convert("L")
        strip = strip.point(lambda v: 0 if v > 200 else 255)
        strip = strip.resize((strip.width * 2, strip.height * 2))
        texts.append(pytesseract.image_to_string(strip, config="--psm 7"))
        crop = img.crop(box).convert("L")
        crop = ImageOps.invert(crop).resize((crop.width * 2, crop.height * 2))
        texts.append(pytesseract.image_to_string(crop))
    except Exception as exc:
        log(f"Tile-OCR fehlgeschlagen: {exc}")
    return " ".join(texts).lower()


def find_season_tile(image_path: str) -> tuple[int, int] | None:
    """Centre of the 'Saisonbeiträge' / 'Season Contributions' tile, if visible."""
    with Image.open(image_path) as raw:
        img = raw.convert("RGB")
        for box in _orange_tiles(img):
            label = _tile_label(img, box)
            if any(w in label for w in SEASON_TILE_WORDS):
                return ((box[0] + box[2]) // 2, (box[1] + box[3]) // 2)
    return None


def _is_alliance_menu(image_path: str) -> bool:
    try:
        text = pytesseract.image_to_string(Image.open(image_path)).lower()
    except Exception as exc:
        log(f"Menü-OCR fehlgeschlagen: {exc}")
        return False
    return any(m in text for m in ALLIANCE_MENU_MARKERS)


def _open_season_contributions() -> bool | None:
    """True = geöffnet, False = Fehler, None = Offseason (Menüeintrag fehlt)."""
    if not _open_alliance_menu():
        return False
    attempts = 2
    for attempt in range(1, attempts + 1):
        if attempt > 1:
            _return_to_city()
            if not _open_alliance_menu():
                return False
        _scroll_alliance_menu_to_season()
        menu = screenshot_temp("season_alliance_menu")
        tile = find_season_tile(menu)
        if tile is None:
            if attempt == attempts and _is_alliance_menu(menu):
                # Menu on screen twice without season tile: real offseason.
                # (2026-12-13: a scroll that did not move the menu was misread
                # as offseason on the first look.)
                log("Offseason – Saisonbeiträge-Kachel nicht vorhanden, Season übersprungen")
                _return_to_city()
                return None
            log(f"Saisonbeiträge-Kachel nicht gefunden ({menu}) – nächster Versuch")
            continue
        sx, sy = tile
        log(f"→ Saisonbeiträge @ ({sx},{sy}) [{attempt}/{attempts}]")
        tap(sx, sy)
        time.sleep(4.0)
        if foreground_package() != PACKAGE:
            return False
        log("→ Season Total Ranking")
        tap(*COORDS_SEASON_TOTAL_TAB)
        time.sleep(2.0)
        if foreground_package() != PACKAGE:
            return False
        check = screenshot_temp("season_screen_check")
        if is_season_ranking_screen(check):
            log("Saisonbeitrags-Ranking bestätigt ✓")
            return True
        log("Saisonbeitrags-Ranking nicht erkannt – nächster Kandidat")
    log("FEHLER: Saisonbeitrags-Ranking nicht erkannt")
    _return_to_city()
    return False


def _select_category(category: dict) -> bool:
    for idx, coords in enumerate(category["ui_candidates"], start=1):
        log(f"→ {category['name']} Tab Kandidat {idx}/{len(category['ui_candidates'])} @ {coords}")
        tap(*coords)
        time.sleep(1.5)
        if foreground_package() != PACKAGE:
            return False
        tap(*COORDS_SEASON_TOTAL_TAB)
        time.sleep(1.2)
        if foreground_package() != PACKAGE:
            return False
        check = screenshot_temp(f"season_{category['key']}_check")
        if not is_season_ranking_screen(check):
            continue
        with Image.open(check) as img:
            active = active_category_tab(img.convert("RGB"))
        if active == category["tab_index"]:
            return True
        log(f"{category['name']}: falscher Tab aktiv ({active}) – nächster Kandidat")
    log(f"FEHLER: {category['name']} Tab konnte nicht geöffnet werden")
    return False


def _first_shot_on_tab(path: str, category: dict) -> bool:
    with Image.open(path) as img:
        return active_category_tab(img.convert("RGB")) == category["tab_index"]


def capture_season_contributions(restart: bool = True) -> list[str]:
    datum = game_date()
    wanted = [c for c in SEASON_CATEGORIES if not _season_already_done(c["manifest_prefix"], datum)]
    if not wanted:
        log(f"Saisonbeiträge für {datum} bereits erfasst ✓")
        return []

    manifests: list[str] = []
    for attempt in range(1, MAX_CAPTURE_ATTEMPTS + 1):
        remaining = [c for c in SEASON_CATEGORIES if not _season_already_done(c["manifest_prefix"], datum)]
        if not remaining:
            return manifests

        force = restart or attempt > 1
        if not spiel_vorbereiten(force_restart=force):
            raise RuntimeError("Spiel konnte nicht vorbereitet werden")

        log(f"Saisonbeiträge-Capture Versuch {attempt}/{MAX_CAPTURE_ATTEMPTS}")
        opened = _open_season_contributions()
        if opened is None:
            return []  # Offseason: exit 0, kein Retry/Alert
        if not opened:
            log("Saisonbeiträge-Navigation fehlgeschlagen – neuer Versuch")
            continue

        crashed = False
        for category in remaining:
            if not _select_category(category):
                crashed = True
                break

            reset_list_to_top(category["name"])
            _settle_at_top()
            shots = capture_screenshots(
                category["manifest_prefix"],
                max_shots=SEASON_MAX_SHOTS,
                progress_threshold=10,
                bounce_threshold=SEASON_BOUNCE_THRESHOLD,
            )
            if not shots or not is_season_ranking_screen(shots[0]) or not _first_shot_on_tab(shots[0], category):
                log(f"{category['name']}: erster Capture-Screen ist kein Saison-Ranking")
                crashed = True
                break
            if foreground_package() != PACKAGE:
                log(f"Spiel-Crash während Capture '{category['name']}' – neuer Versuch")
                crashed = True
                break

            manifests.append(save_manifest({
                "type": "season_contribution_ranking",
                "workflow": category["manifest_prefix"],
                "name": category["name"],
                "sheet": category["sheet"],
                "date": datum,
                "captured_at": datetime.now().isoformat(),
                "screens": shots,
                "ocr_done": False,
            }, category["manifest_prefix"]))

        if crashed:
            continue
        return manifests

    raise RuntimeError(
        f"Saisonbeiträge-Capture nach {MAX_CAPTURE_ATTEMPTS} Versuchen fehlgeschlagen "
        "(Navigation/Erkennung oder Spiel-Crash)"
    )
