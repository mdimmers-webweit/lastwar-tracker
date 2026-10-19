#!/usr/bin/env python3
"""Find the daily VS badge (below Warzone Duel) and Ranking tab."""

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
    find_vs_button_candidates,
    is_vs_ranking_screen,
)


def title(path: str) -> str:
    im = Image.open(path).convert("RGB")
    return " ".join(
        pytesseract.image_to_string(im.crop((0, 0, im.width, 140))).split()
    )[:120]


def main() -> int:
    if not spiel_vorbereiten(force_restart=True):
        print("PREP_FAIL", flush=True)
        return 1

    city = screenshot_temp("city_vs_stack")
    shutil.copy(city, "/tmp/city_vs_stack.png")
    cands = find_vs_button_candidates(city)
    print("OLD_CANDS", cands, flush=True)

    # Explicit stack taps below Events / Warzone
    taps = [
        ("y160", 555, 160),
        ("y185", 555, 185),
        ("y210", 555, 210),
        ("y235", 555, 235),
        ("y255", 555, 255),
        ("y275", 555, 275),
        ("y295", 555, 295),
        ("y315", 555, 315),
        ("y335", 555, 335),
        ("y355", 555, 355),
        ("y380", 555, 380),
        ("y400", 548, 400),
        ("float_vs", 520, 525),
    ]
    for label, x, y in taps:
        for _ in range(3):
            press_back()
            time.sleep(0.6)
        if not ensure_city_view(max_cycles=10):
            print(label, "NO_CITY", flush=True)
            continue
        tap(x, y)
        time.sleep(3.0)
        if foreground_package() != PACKAGE:
            print(label, "CRASH", flush=True)
            spiel_vorbereiten(force_restart=True)
            continue
        p = screenshot_temp(f"stack_{label}")
        shutil.copy(p, f"/tmp/stack_{label}.png")
        t = title(p).upper()
        rank = is_vs_ranking_screen(p)
        print(f"{label} @({x},{y}) rank={rank} title={t!r}", flush=True)
        if rank or "ALLIANCE DUEL" in t or (
            "RANKING" in t and "STRENGTH" not in t and "WARZONE" not in t
        ):
            print("HUB_CANDIDATE", label, x, y, flush=True)
            # Try Ranking tabs on this hub
            for rx, ry in [
                (430, 940),
                (450, 935),
                (400, 940),
                (480, 930),
                (300, 940),
                (200, 940),
            ]:
                tap(rx, ry)
                time.sleep(2.5)
                if foreground_package() != PACKAGE:
                    print("  rank CRASH", rx, ry, flush=True)
                    break
                p2 = screenshot_temp(f"rank_{label}_{rx}_{ry}")
                shutil.copy(p2, f"/tmp/rank_{label}_{rx}_{ry}.png")
                t2 = title(p2).upper()
                ok = is_vs_ranking_screen(p2)
                print(f"  rank @({rx},{ry}) ok={ok} title={t2!r}", flush=True)
                if ok or (t2.startswith("RANKING") and "STRENGTH" not in t2):
                    print("FOUND", label, x, y, "->", rx, ry, flush=True)
                    return 0
                press_back()
                time.sleep(1.2)

    print("NOT_FOUND", flush=True)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
