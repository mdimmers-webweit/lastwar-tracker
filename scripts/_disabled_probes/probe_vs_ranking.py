#!/usr/bin/env python3
"""Probe Warzone Duel → Daily Ranking path after UI update."""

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
from src.capture.vs import (  # noqa: E402
    COORDS_VS,
    find_vs_button_candidates,
    is_vs_ranking_screen,
)


def ocr_region(path: str, y0: float, y1: float) -> str:
    im = Image.open(path).convert("RGB")
    t = pytesseract.image_to_string(
        im.crop((0, int(im.height * y0), im.width, int(im.height * y1)))
    ).replace("\n", " ")
    return " ".join(t.split())[:140]


def reopen_vs() -> str:
    for _ in range(3):
        press_back()
        time.sleep(0.8)
    if not ensure_city_view(max_cycles=10):
        raise RuntimeError("city lost")
    cands = find_vs_button_candidates()
    vx, vy = (cands[0][0], cands[0][1]) if cands else COORDS_VS
    tap(vx, vy)
    time.sleep(3.5)
    if foreground_package() != PACKAGE:
        raise RuntimeError("game crashed after VS open")
    return screenshot_temp("vs_reopen")


def try_tap(label: str, x: int, y: int) -> tuple[bool, str]:
    tap(x, y)
    time.sleep(2.5)
    if foreground_package() != PACKAGE:
        print(f"{label} CRASH", flush=True)
        return False, ""
    p = screenshot_temp(f"vs_try_{label}")
    shutil.copy(p, f"/tmp/vs_try_{label}.png")
    rank = is_vs_ranking_screen(p)
    title = ocr_region(p, 0.0, 0.16)
    print(f"{label} @({x},{y}) rank={rank} title={title!r}", flush=True)
    return rank, p


def main() -> int:
    ok = spiel_vorbereiten(force_restart=True)
    print("PREP", ok, flush=True)
    if not ok:
        return 1

    p0 = reopen_vs()
    shutil.copy(p0, "/tmp/vs_map_0.png")
    print("HUB", ocr_region(p0, 0.0, 0.16), "|", ocr_region(p0, 0.86, 1.0), flush=True)

    # Top tabs under WARZONE DUEL title (~y=70-100)
    top_tabs = [
        ("match_info", 100, 85),
        ("weekly_results", 300, 85),
        ("capitol_war", 500, 85),
        ("weekly_results2", 280, 95),
        ("weekly_results3", 320, 75),
    ]
    for label, x, y in top_tabs:
        reopen_vs()
        rank, _ = try_tap(label, x, y)
        if rank:
            print("FOUND", label, x, y, flush=True)
            return 0

    # Record / Grouping bottom (avoid Rewards ~480-560 which crashes)
    bottom = [
        ("grouping", 200, 970),
        ("record", 340, 970),
        ("record2", 360, 960),
        ("grouping2", 180, 960),
    ]
    for label, x, y in bottom:
        reopen_vs()
        rank, p = try_tap(label, x, y)
        if rank:
            print("FOUND", label, x, y, flush=True)
            return 0
        # From Record/Grouping, try tapping Ranking-like mid/top areas
        for sub, sx, sy in [
            ("sub_rank_tab", 150, 90),
            ("sub_daily", 150, 120),
            ("sub_mid", 300, 200),
            ("sub_list", 300, 400),
        ]:
            rank, _ = try_tap(f"{label}_{sub}", sx, sy)
            if rank:
                print("FOUND", label, x, y, "then", sub, sx, sy, flush=True)
                return 0
            # back one level within hub
            press_back()
            time.sleep(1.2)
            if foreground_package() != PACKAGE:
                break

    print("NOT_FOUND", flush=True)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
