#!/usr/bin/env python3
"""Open VS hub, tap Weekly Results, look for Daily Ranking."""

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


def title(path: str) -> str:
    im = Image.open(path).convert("RGB")
    t = pytesseract.image_to_string(
        im.crop((0, 0, im.width, int(im.height * 0.22)))
    ).replace("\n", " ")
    return " ".join(t.split())[:160]


def open_vs() -> None:
    for _ in range(4):
        press_back()
        time.sleep(0.7)
    if not ensure_city_view(max_cycles=12):
        raise RuntimeError("no city")
    cands = find_vs_button_candidates()
    print("cands", cands, flush=True)
    vx, vy = (cands[0][0], cands[0][1]) if cands else COORDS_VS
    tap(vx, vy)
    time.sleep(3.5)
    if foreground_package() != PACKAGE:
        raise RuntimeError("crash after VS")


def main() -> int:
    if not spiel_vorbereiten(force_restart=True):
        print("PREP_FAIL", flush=True)
        return 1
    open_vs()
    p = screenshot_temp("vs_hub")
    shutil.copy(p, "/tmp/vs_hub.png")
    print("HUB", title(p), flush=True)

    # Weekly Results tab candidates (top row under title)
    for label, x, y in [
        ("wr1", 300, 85),
        ("wr2", 280, 90),
        ("wr3", 320, 80),
        ("wr4", 340, 95),
        ("wr5", 260, 100),
    ]:
        open_vs()
        tap(x, y)
        time.sleep(2.5)
        if foreground_package() != PACKAGE:
            print(label, "CRASH", flush=True)
            # recover
            spiel_vorbereiten(force_restart=True)
            continue
        p = screenshot_temp(f"vs_{label}")
        shutil.copy(p, f"/tmp/vs_{label}.png")
        rank = is_vs_ranking_screen(p)
        print(label, f"@({x},{y})", "rank", rank, title(p), flush=True)
        if rank:
            print("FOUND_WEEKLY", x, y, flush=True)
            return 0
        # If Weekly Results opened a different hub, try Daily Rank / Ranking sub-taps
        for sx, sy in [(120, 140), (200, 140), (300, 140), (120, 180), (300, 200)]:
            tap(sx, sy)
            time.sleep(2.0)
            if foreground_package() != PACKAGE:
                print("sub CRASH", sx, sy, flush=True)
                break
            p2 = screenshot_temp(f"vs_{label}_sub_{sx}_{sy}")
            shutil.copy(p2, f"/tmp/vs_{label}_sub_{sx}_{sy}.png")
            rank2 = is_vs_ranking_screen(p2)
            print(f"  sub({sx},{sy}) rank", rank2, title(p2), flush=True)
            if rank2:
                print("FOUND_PATH", label, x, y, "->", sx, sy, flush=True)
                return 0

    # Record bottom (safe-ish; avoid Rewards)
    open_vs()
    tap(340, 970)
    time.sleep(2.5)
    p = screenshot_temp("vs_record")
    shutil.copy(p, "/tmp/vs_record.png")
    print("RECORD", title(p), "rank", is_vs_ranking_screen(p), flush=True)
    if is_vs_ranking_screen(p):
        print("FOUND_RECORD", 340, 970, flush=True)
        return 0

    print("NOT_FOUND", flush=True)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
