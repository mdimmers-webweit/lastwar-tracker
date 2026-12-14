"""Season map scan (read-only): jump to coordinates in a warzone and screenshot each field.

Only searches coordinates and opens info popups. Never taps attack, declare,
abandon or upgrade buttons. Use the tablet only while the user is not playing:
starting the game logs the account in on the tablet and kicks the phone.

Usage (on the Pi, from the repo root):
  python3 scripts/map/map_scan.py --restart 799,20 899,20 949,149
  python3 scripts/map/map_scan.py --out results/map_scan/east 979,99 979,199

Options:
  --restart     restart the game first (base.spiel_vorbereiten), needed when the game is closed
  --out DIR     output folder (default results/map_scan); files are s_<x>_<y>.png
  --no-sheet    skip the label sheet (labels.png: owner/level/timer strip of every field)

Coordinates are local to warzone #8189 (selected in the search window).
Banks sit at x/y = ..99 (edge strips at 20 and 979), cities/outposts at ..49.
"""
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
os.chdir(ROOT)

from PIL import Image  # noqa: E402
from src.capture import base as b  # noqa: E402

LABEL_BOX = (300, 690, 1100, 880)     # owner / level / timer strip of the info popup
SEARCH_BTN = (1000, 286)
MAGNIFIER = (72, 1500)
WORLD_TOGGLE = (1086, 1830)            # "WELT"/"BASIS" toggle; only tap from city view
WARZONE_DROPDOWN = (458, 292)
# dropdown rows (y) in the search window; order seen 14.12.2026
ZONE_ROWS = {"1553": 355, "1564": 427, "1471": 499, "1547": 571, "8189": 642,
             "1550": 714, "1456": 786, "1464": 858, "1474": 930}
WARZONE_8189 = (362, ZONE_ROWS[os.environ.get("MAP_ZONE", "8189")])
X_FIELD, Y_FIELD = (626, 290), (864, 290)


def parse_args(argv):
    restart, sheet, out, cells = False, True, ROOT / "results" / "map_scan", []
    i = 0
    while i < len(argv):
        a = argv[i]
        if a == "--restart":
            restart = True
        elif a == "--no-sheet":
            sheet = False
        elif a == "--out":
            out = Path(argv[i + 1]); i += 1
        else:
            x, y = a.split(",")
            cells.append((x.strip(), y.strip()))
        i += 1
    if not cells:
        raise SystemExit(__doc__)
    return restart, sheet, out, cells


def main(argv):
    restart, sheet, out, cells = parse_args(argv)
    out.mkdir(parents=True, exist_ok=True)
    chk = str(out / "chk.png")

    def px(x, y):
        b.screenshot_to_path(chk)
        return Image.open(chk).convert("RGB").getpixel((x, y))

    def search_open():
        r, g, bb = px(*SEARCH_BTN)
        return bb > 170 and r < 60 and g > 110

    with b.file_lock(b.LOCK_FILE):
        if restart and not b.spiel_vorbereiten(force_restart=True):
            print("GAME PREP FAILED"); return 1
        b.tap(*MAGNIFIER); time.sleep(2.5)
        if not search_open():
            b.press_back(); time.sleep(1.5)
            b.tap(*WORLD_TOGGLE); time.sleep(6)
            b.tap(*MAGNIFIER); time.sleep(2.5)
        if not search_open():
            print("SEARCH NOT OPEN at start"); return 3
        b.tap(*WARZONE_DROPDOWN); time.sleep(1.5)
        b.tap(*WARZONE_8189); time.sleep(1.5)
        print("cells", len(cells), flush=True)
        done = []
        for x, y in cells:
            if not search_open():
                b.tap(*MAGNIFIER); time.sleep(2.0)
                if not search_open():
                    print("SEARCH NOT OPEN at", x, y); break
            for field, val in ((X_FIELD, x), (Y_FIELD, y)):
                b.tap(*field); time.sleep(1.0)
                b.adb("shell", "input", "keyevent", *(["67"] * 6)); time.sleep(0.3)
                b.adb("shell", "input", "text", val); time.sleep(0.5)
                b.adb("shell", "input", "keyevent", "66"); time.sleep(1.0)
            b.tap(*SEARCH_BTN); time.sleep(4.5)
            b.screenshot_to_path(str(out / f"s_{x}_{y}.png"))
            done.append((x, y)); print("shot", x, y, flush=True)

    if sheet and done:
        w, h = LABEL_BOX[2] - LABEL_BOX[0], LABEL_BOX[3] - LABEL_BOX[1]
        rows = (len(done) + 1) // 2
        img = Image.new("RGB", (w * 2, h * rows), "white")
        for i, (x, y) in enumerate(done):
            img.paste(Image.open(out / f"s_{x}_{y}.png").crop(LABEL_BOX), ((i % 2) * w, (i // 2) * h))
        img.save(out / "labels.png")
        print("sheet", out / "labels.png  (order left-right, top-down:", " ".join(f"{x}/{y}" for x, y in done) + ")")
    print("DONE")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
