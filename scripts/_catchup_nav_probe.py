#!/usr/bin/env python3
"""One-shot nav probe for catch-up (no force-stop)."""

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
from src.capture.vs import find_vs_button_candidates, is_vs_ranking_screen

SERIAL = "192.168.178.98:5555"
OUT = Path("/tmp/lw_catchup")
OUT.mkdir(parents=True, exist_ok=True)
SHOT = OUT / "w.png"


def shot() -> str:
    with open(SHOT, "wb") as f:
        subprocess.check_call(
            ["adb", "-s", SERIAL, "exec-out", "screencap", "-p"], stdout=f
        )
    return str(SHOT)


def ocr_box(path: str, box: tuple[int, int, int, int]) -> str:
    im = Image.open(path).convert("RGB")
    return " ".join(pytesseract.image_to_string(im.crop(box)).split())


def wait_city(max_iter: int = 50) -> None:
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

    for i in range(max_iter):
        path = shot()
        st = match_start_screen(path)
        city, cl, cr = match_city_state(path)
        ch = match_character_dialog(path)
        print(
            f"{i}: start={st} city=({city},{cl},{cr}) char={ch} sz={SHOT.stat().st_size}",
            flush=True,
        )
        if city and 50 < cr < 3500 and cl > 50:
            t = ocr_box(path, (0, 0, 600, 80)).upper()
            if "WARZONE" not in t and "RANKING" not in t:
                print("CITY_OK", flush=True)
                return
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
        time.sleep(5)
    raise SystemExit("no city")


def main() -> int:
    wait_city()
    shutil.copy(SHOT, OUT / "city_ok.png")
    Image.open(SHOT).convert("RGB").crop((450, 80, 600, 450)).save(OUT / "event_stack.png")
    print("stack OCR", ocr_box(str(SHOT), (450, 80, 600, 450)), flush=True)
    print("VS cands", find_vs_button_candidates(str(SHOT)), flush=True)

    for name, x, y in [
        ("events_est", 555, 130),
        ("events2", 555, 110),
        ("events3", 540, 150),
    ]:
        tap(x, y)
        time.sleep(2.5)
        p = screenshot_temp(f"try_{name}")
        shutil.copy(p, OUT / f"{name}.png")
        print(
            name,
            ocr_box(p, (0, 0, 600, 200)),
            "|",
            ocr_box(p, (0, 880, 600, 1024)),
            "rank",
            is_vs_ranking_screen(p),
            flush=True,
        )
        press_back()
        time.sleep(1.2)

    print("OPEN ALLIANCE", flush=True)
    tap(558, 724)
    time.sleep(4.0)
    if foreground_package() != PACKAGE:
        print("CRASH after alliance", flush=True)
        return 2
    p = screenshot_temp("alli")
    shutil.copy(p, OUT / "alli.png")
    print("alli", ocr_box(p, (0, 0, 600, 100)), flush=True)
    print("alli body", ocr_box(p, (0, 100, 600, 900))[:500], flush=True)
    data = pytesseract.image_to_data(Image.open(p), output_type=pytesseract.Output.DICT)
    keys = (
        "war",
        "event",
        "season",
        "contrib",
        "strength",
        "rank",
        "duel",
        "tech",
        "gift",
        "assist",
        "activ",
    )
    for i, t in enumerate(data["text"]):
        if t.strip() and any(k in t.lower() for k in keys):
            cx = data["left"][i] + data["width"][i] // 2
            cy = data["top"][i] + data["height"][i] // 2
            print(f"  '{t}' center=({cx},{cy})", flush=True)

    swipe(300, 820, 300, 300, 550)
    time.sleep(2.0)
    p = screenshot_temp("alli_sc")
    shutil.copy(p, OUT / "alli_sc.png")
    print("alli_sc", ocr_box(p, (0, 100, 600, 900))[:500], flush=True)
    data = pytesseract.image_to_data(Image.open(p), output_type=pytesseract.Output.DICT)
    for i, t in enumerate(data["text"]):
        if t.strip() and any(k in t.lower() for k in keys):
            cx = data["left"][i] + data["width"][i] // 2
            cy = data["top"][i] + data["height"][i] // 2
            print(f"  sc '{t}' center=({cx},{cy})", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
