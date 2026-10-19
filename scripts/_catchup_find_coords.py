#!/usr/bin/env python3
"""Catch-up nav: find Season Contributions + Alliance Duel Ranking (no force-stop)."""

from __future__ import annotations

import shutil
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import pytesseract
from PIL import Image

from src.capture.base import (
    PACKAGE,
    dismiss_character_dialog,
    dismiss_start_screen,
    foreground_package,
    match_character_dialog,
    match_city_state,
    match_start_screen,
    press_back,
    screenshot_temp,
    swipe,
    tap,
)
from src.capture.season_contributions import is_season_ranking_screen
from src.capture.vs import find_vs_button_candidates, is_vs_ranking_screen

SERIAL = "192.168.178.98:5555"
OUT = Path("/tmp/lw_catchup")
OUT.mkdir(parents=True, exist_ok=True)


def shot(name: str) -> str:
    path = OUT / f"{name}.png"
    with open(path, "wb") as f:
        subprocess.check_call(
            ["adb", "-s", SERIAL, "exec-out", "screencap", "-p"], stdout=f
        )
    return str(path)


def ocr(path: str, box: tuple[int, int, int, int] | None = None) -> str:
    im = Image.open(path).convert("RGB")
    if box:
        im = im.crop(box)
    return " ".join(pytesseract.image_to_string(im).split())


def word_centers(path: str, keys: tuple[str, ...]) -> list[tuple[str, int, int]]:
    im = Image.open(path).convert("RGB")
    data = pytesseract.image_to_data(im, output_type=pytesseract.Output.DICT)
    hits: list[tuple[str, int, int]] = []
    for i, t in enumerate(data["text"]):
        if not t.strip():
            continue
        low = t.lower()
        if any(k in low for k in keys):
            cx = data["left"][i] + data["width"][i] // 2
            cy = data["top"][i] + data["height"][i] // 2
            hits.append((t, cx, cy))
    return hits


def looks_like_city(path: str) -> bool:
    city, cl, cr = match_city_state(path)
    if not (city and cl > 50 and 50 < cr < 3500):
        return False
    top = ocr(path, (0, 0, 600, 90)).upper()
    if any(x in top for x in ("WARZONE", "RANKING", "EVENTS", "ALLIANCE", "VERSION")):
        return False
    # Real city usually has quest / chat chatter near bottom
    bot = ocr(path, (0, 880, 450, 1024)).upper()
    if "GROUPING" in bot or "REWARDS" in bot:
        return False
    return True


def wait_city() -> str:
    if foreground_package() != PACKAGE:
        subprocess.check_call(
            [
                "adb",
                "-s",
                SERIAL,
                "shell",
                "monkey",
                "-p",
                PACKAGE,
                "-c",
                "android.intent.category.LAUNCHER",
                "1",
            ]
        )
        time.sleep(8)
    for i in range(60):
        path = shot(f"wait_{i}")
        st = match_start_screen(path)
        ch = match_character_dialog(path)
        city, cl, cr = match_city_state(path)
        print(f"wait {i}: start={st} city=({city},{cl},{cr}) char={ch} like={looks_like_city(path)}", flush=True)
        if looks_like_city(path):
            print("CITY_OK", path, flush=True)
            return path
        if st:
            dismiss_start_screen(path)
            time.sleep(10)
            continue
        if ch:
            dismiss_character_dialog(path)
            time.sleep(2)
            continue
        if cl > 50 and cr < 50:
            press_back()
            time.sleep(1.2)
            continue
        # stuck splash / loading
        time.sleep(5)
    raise SystemExit("no city")


def back_city() -> str:
    for _ in range(8):
        path = shot("back")
        if looks_like_city(path):
            return path
        press_back()
        time.sleep(1.1)
    return wait_city()


def main() -> int:
    wait_city()

    # --- Alliance → Season Contributions ---
    print("=== ALLIANCE / SEASON ===", flush=True)
    tap(558, 724)
    time.sleep(3.5)
    if foreground_package() != PACKAGE:
        print("CRASH alliance", flush=True)
        return 2
    p = shot("alliance_top")
    print("alli top", ocr(p, (0, 0, 600, 80)), flush=True)
    print("hits", word_centers(p, ("war", "season", "contrib", "strength", "rank", "event", "duel")), flush=True)

    # Scroll until Season Contributions visible
    season_xy = None
    for scroll in range(4):
        hits = word_centers(p, ("season", "contrib", "contribution", "milestone"))
        print(f"scroll{scroll} hits", hits, flush=True)
        # Prefer Contributions over Milestones
        for t, cx, cy in hits:
            if "contrib" in t.lower() or (t.lower() == "season" and cy > 500):
                # if we only saw "Season" near Contributions label, pair with next
                season_xy = (cx, cy)
        # Look for two-word: find Contributions specifically
        for t, cx, cy in hits:
            if "contrib" in t.lower():
                season_xy = (cx, cy)
                break
        if season_xy and any("contrib" in t.lower() for t, _, _ in hits):
            break
        swipe(300, 820, 300, 320, 550)
        time.sleep(1.8)
        p = shot(f"alliance_sc_{scroll}")
        print("OCR", ocr(p)[:250], flush=True)

    if season_xy:
        # Tap slightly above label center (icon is above text)
        x, y = season_xy[0], max(200, season_xy[1] - 40)
        print(f"TAP Season Contributions @ ({x},{y})", flush=True)
        tap(x, y)
        time.sleep(4.0)
        p = shot("season_opened")
        print("season opened", ocr(p, (0, 0, 600, 160)), "is_season", is_season_ranking_screen(p), flush=True)
        # Total tab
        tap(396, 146)
        time.sleep(2.0)
        p = shot("season_total")
        print("season total", ocr(p, (0, 0, 600, 200)), "is_season", is_season_ranking_screen(p), flush=True)
        print("SEASON_COORDS", (x, y), flush=True)
    else:
        print("SEASON_NOT_FOUND", flush=True)

    back_city()

    # --- Alliance Wars / Alliance Duel ---
    print("=== ALLIANCE WARS / DUEL ===", flush=True)
    tap(558, 724)
    time.sleep(3.5)
    p = shot("alli2")
    print("alli2", ocr(p)[:300], flush=True)
    hits = word_centers(p, ("war", "wars", "duel", "help", "gift", "event"))
    print("hits", hits, flush=True)
    wars = [(t, x, y) for t, x, y in hits if "war" in t.lower()]
    if wars:
        t, x, y = wars[0]
        print(f"TAP {t} @ ({x},{y})", flush=True)
        tap(x, max(150, y - 30))
        time.sleep(3.5)
        p = shot("wars_open")
        print("wars", ocr(p, (0, 0, 600, 200)), "|", ocr(p, (0, 880, 600, 1024)), flush=True)
        # Ranking button?
        rhits = word_centers(p, ("rank", "reward", "grouping", "record"))
        print("rank hits", rhits, flush=True)
        for t, x, y in rhits:
            if "rank" in t.lower():
                print(f"TAP Ranking @ ({x},{y})", flush=True)
                tap(x, y)
                time.sleep(3.0)
                p = shot("rank_open")
                print(
                    "rank",
                    ocr(p, (0, 0, 600, 200)),
                    "is_vs",
                    is_vs_ranking_screen(p),
                    flush=True,
                )
                print("VS_RANK_COORDS", (x, y), flush=True)
                break

    # Also try city VS cand but verify Alliance Duel
    back_city()
    print("=== CITY VS CAND ===", flush=True)

    cands = find_vs_button_candidates()
    print("cands", cands, flush=True)
    if cands:
        vx, vy, n = cands[0]
        tap(vx, vy)
        time.sleep(3.0)
        p = shot("vs_cand")
        title = ocr(p, (0, 0, 600, 160))
        bot = ocr(p, (0, 880, 600, 1024))
        print("vs_cand", title, "|", bot, flush=True)
        if "ALLIANCE DUEL" in title.upper() or "TODAY" in title.upper():
            rhits = word_centers(p, ("rank", "reward"))
            print("duel rank hits", rhits, flush=True)
            for t, x, y in rhits:
                if "rank" in t.lower():
                    tap(x, y)
                    time.sleep(3.0)
                    p = shot("duel_rank")
                    print(
                        "duel_rank",
                        ocr(p, (0, 0, 600, 200)),
                        "is_vs",
                        is_vs_ranking_screen(p),
                        flush=True,
                    )
                    print("VS_RANK_COORDS", (x, y), flush=True)
                    break
        elif "WARZONE" in title.upper():
            print("VS cand opens WARZONE (wrong for daily rank)", flush=True)
            # Try Weekly Results tab
            tap(300, 85)
            time.sleep(2.5)
            p = shot("weekly")
            print("weekly", ocr(p, (0, 0, 600, 200)), "is_vs", is_vs_ranking_screen(p), flush=True)

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
