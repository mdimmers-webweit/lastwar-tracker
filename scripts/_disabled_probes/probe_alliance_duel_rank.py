#!/usr/bin/env python3
"""Probe Alliance Duel → Ranking after UI update 1.0.334."""

from __future__ import annotations

import shutil
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import pytesseract  # noqa: E402
from PIL import Image  # noqa: E402

from src.capture.base import (  # noqa: E402
    PACKAGE,
    ensure_city_view,
    foreground_package,
    press_back,
    screenshot_temp,
    spiel_vorbereiten,
    tap,
)
from src.capture.vs import is_vs_ranking_screen  # noqa: E402


def ocr_top(path: str) -> str:
    im = Image.open(path).convert("RGB")
    t = pytesseract.image_to_string(im.crop((0, 0, im.width, 160)))
    return " ".join(t.split())[:120]


def reopen_alliance_duel() -> str:
    for _ in range(4):
        press_back()
        time.sleep(0.7)
    if not ensure_city_view(max_cycles=12):
        raise RuntimeError("city lost")
    # Prefer floating VS badge, then sidebar trophy/duel slot.
    for x, y, label in (
        (520, 525, "float_vs"),
        (560, 248, "sidebar_248"),
        (555, 270, "sidebar_270"),
        (560, 290, "sidebar_290"),
    ):
        tap(x, y)
        time.sleep(3.0)
        if foreground_package() != PACKAGE:
            raise RuntimeError(f"crash after {label}")
        p = screenshot_temp(f"open_{label}")
        title = ocr_top(p).upper()
        print(f"OPEN {label} @({x},{y}) title={title!r}", flush=True)
        if "ALLIANCE DUEL" in title or "TODAY" in title or "BASE EXPANSION" in title:
            shutil.copy(p, "/tmp/alliance_duel_hub.png")
            return p
        if "WARZONE DUEL" in title and "ALLIANCE" not in title:
            press_back()
            time.sleep(1.0)
            ensure_city_view(max_cycles=8)
            continue
        press_back()
        time.sleep(1.0)
        ensure_city_view(max_cycles=8)
    raise RuntimeError("Alliance Duel hub not found")


def main() -> int:
    ok = spiel_vorbereiten(force_restart=True)
    print("PREP", ok, flush=True)
    if not ok:
        return 1

    hub = reopen_alliance_duel()
    print("HUB", ocr_top(hub), flush=True)

    # Ranking left of Reward; keep Y < 960 (system nav starts ~976).
    candidates = [
        (430, 940),
        (450, 935),
        (470, 930),
        (490, 925),
        (410, 945),
        (500, 920),
        (520, 925),
        (440, 920),
    ]
    for x, y in candidates:
        reopen_alliance_duel()
        tap(x, y)
        time.sleep(2.8)
        if foreground_package() != PACKAGE:
            print(f"CRASH @({x},{y})", flush=True)
            continue
        p = screenshot_temp(f"rank_{x}_{y}")
        shutil.copy(p, f"/tmp/rank_{x}_{y}.png")
        title = ocr_top(p)
        ok_rank = is_vs_ranking_screen(p)
        print(f"TRY @({x},{y}) rank={ok_rank} title={title!r}", flush=True)
        if ok_rank or "RANKING" in title.upper():
            print("FOUND", x, y, flush=True)
            return 0

    print("NOT_FOUND", flush=True)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
