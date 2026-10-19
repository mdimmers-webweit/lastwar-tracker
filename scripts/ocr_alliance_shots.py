#!/usr/bin/env python3
from __future__ import annotations

import glob
import os
import sys

import pytesseract
from PIL import Image

KEYS = (
    "season",
    "contrib",
    "strength",
    "rank",
    "event",
    "war",
    "duel",
    "activ",
    "point",
    "assist",
    "wars",
    "total",
)


def main() -> None:
    paths = sorted(
        glob.glob("screenshots/alliance_menu*.png")
        + glob.glob("screenshots/probe_alliance*.png")
        + glob.glob("/tmp/ally*.png")
        + glob.glob("/tmp/lw_catchup/alli*.png"),
        key=os.path.getmtime,
    )[-8:]
    for path in paths:
        im = Image.open(path).convert("RGB")
        print("===", path, "===")
        print("FULL", " ".join(pytesseract.image_to_string(im).split())[:400])
        data = pytesseract.image_to_data(im, output_type=pytesseract.Output.DICT)
        for i, text in enumerate(data["text"]):
            if not text.strip():
                continue
            if any(k in text.lower() for k in KEYS):
                cx = data["left"][i] + data["width"][i] // 2
                cy = data["top"][i] + data["height"][i] // 2
                print(f"  {text!r} center=({cx},{cy})")


if __name__ == "__main__":
    os.chdir(os.path.expanduser("~/lastwar"))
    main()
