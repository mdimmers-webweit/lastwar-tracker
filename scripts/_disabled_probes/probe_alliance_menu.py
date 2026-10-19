#!/usr/bin/env python3
"""OCR Alliance menu for Season/Wars/Duel after UI update."""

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
    match_city_state,
    press_back,
    screenshot_temp,
    spiel_vorbereiten,
    swipe,
    tap,
)
from src.capture.vs import find_vs_button_candidates, is_vs_ranking_screen  # noqa: E402


def title(path: str) -> str:
    im = Image.open(path).convert("RGB")
    return " ".join(
        pytesseract.image_to_string(im.crop((0, 0, im.width, 120))).split()
    )[:100]


def dump_keywords(path: str, prefix: str) -> None:
    data = pytesseract.image_to_data(
        Image.open(path), output_type=pytesseract.Output.DICT
    )
    keys = (
        "war",
        "season",
        "contrib",
        "strength",
        "rank",
        "duel",
        "event",
        "gift",
        "tech",
        "activ",
        "point",
        "assist",
        "total",
        "today",
    )
    for i, t in enumerate(data["text"]):
        if not t.strip():
            continue
        if any(k in t.lower() for k in keys):
            cx = data["left"][i] + data["width"][i] // 2
            cy = data["top"][i] + data["height"][i] // 2
            print(f"{prefix} '{t}' @({cx},{cy})", flush=True)


def main() -> int:
    ok = spiel_vorbereiten(force_restart=True)
    print("PREP", ok, flush=True)
    if not ok:
        return 1

    shot = screenshot_temp("city_now")
    shutil.copy(shot, "/tmp/city_now.png")
    print("CITY", match_city_state(shot), title(shot), flush=True)
    print("VS_CANDS", find_vs_button_candidates(shot), flush=True)

    print("=== ALLIANCE ===", flush=True)
    tap(558, 724)
    time.sleep(3.5)
    p = screenshot_temp("ally0")
    shutil.copy(p, "/tmp/ally0.png")
    print("ally0", title(p), flush=True)
    dump_keywords(p, "ally0")

    for n in range(1, 4):
        swipe(300, 820, 300, 320, 500)
        time.sleep(1.8)
        p = screenshot_temp(f"ally{n}")
        shutil.copy(p, f"/tmp/ally{n}.png")
        print(f"ally{n}", title(p), flush=True)
        dump_keywords(p, f"ally{n}")

    press_back()
    time.sleep(1)
    ensure_city_view(max_cycles=8)
    tap(558, 724)
    time.sleep(3)

    for label, xy in [
        ("ally_wars", (150, 430)),
        ("ally_events", (150, 700)),
        ("strength", (450, 620)),
    ]:
        tap(*xy)
        time.sleep(2.5)
        if foreground_package() != PACKAGE:
            print(label, "CRASH", flush=True)
            break
        p = screenshot_temp(label)
        shutil.copy(p, f"/tmp/{label}.png")
        print(label, title(p), "rank", is_vs_ranking_screen(p), flush=True)
        press_back()
        time.sleep(1.5)
        city, _, _ = match_city_state(screenshot_temp("c"))
        if city:
            tap(558, 724)
            time.sleep(3)

    print("DONE", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
