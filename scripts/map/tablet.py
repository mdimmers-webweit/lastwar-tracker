"""Single tablet actions over ADB, for inspecting the game by hand (on the Pi, from the repo root).

  python3 scripts/map/tablet.py shot now                 -> results/map_scan/x_now.png
  python3 scripts/map/tablet.py tap 1116 1358 wait 2 shot menu
  python3 scripts/map/tablet.py swipe 600 1250 600 400 550 back

Commands can be chained: tap X Y | swipe X1 Y1 X2 Y2 MS | back | wait S | shot NAME
Never confirm the "anderes Gerät" or "Spiel verlassen?" dialogs (cancel: tap 420 1065).
Never tap attack, declare, abandon (trash) or upgrade buttons.
"""
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
os.chdir(ROOT)

from src.capture import base as b  # noqa: E402

OUT = ROOT / "results" / "map_scan"


def main(a):
    if not a:
        raise SystemExit(__doc__)
    OUT.mkdir(parents=True, exist_ok=True)
    i = 0
    while i < len(a):
        c = a[i]
        if c == "tap":
            b.tap(int(a[i + 1]), int(a[i + 2])); i += 3
        elif c == "swipe":
            b.swipe(*(int(v) for v in a[i + 1:i + 6])); i += 6
        elif c == "back":
            b.press_back(); i += 1
        elif c == "wait":
            time.sleep(float(a[i + 1])); i += 2
        elif c == "shot":
            path = OUT / f"x_{a[i + 1]}.png"
            b.screenshot_to_path(str(path)); print(path); i += 2
        else:
            raise SystemExit("unknown command: " + c)


if __name__ == "__main__":
    main(sys.argv[1:])
