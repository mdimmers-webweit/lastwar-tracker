#!/usr/bin/env python3
"""Exclusive VS Mon 2026-10-12 own+opp capture (hardened LMK path)."""
from __future__ import annotations

import json
import os
import sys

ROOT = "/home/admin/lastwar"
sys.path.insert(0, ROOT)
os.chdir(ROOT)
os.environ["LASTWAR_VS_ONLY_DATE"] = "2026-10-12"

from src.capture.base import (  # noqa: E402
    LOCK_FILE,
    adb_verbinden,
    file_lock,
    log,
    match_tips_confirm,
    stop_game,
)
import src.capture.vs as vsmod  # noqa: E402
from src.capture.vs import is_vs_ranking_screen  # noqa: E402

vsmod.MAX_CAPTURE_ATTEMPTS = 12
PID_FILE = "/tmp/vs_mon_exclusive.pid"


def main() -> int:
    if not adb_verbinden():
        return 1
    with open(PID_FILE, "w", encoding="utf-8") as f:
        f.write(str(os.getpid()))
    with file_lock(LOCK_FILE):
        manifests = vsmod.capture_vs(restart=True)
        log(f"VS Mon fertig: {len(manifests)} Manifeste: {manifests}")
        complete = True
        for m in manifests:
            print("MANIFEST", m, flush=True)
            with open(m, encoding="utf-8") as fh:
                data = json.load(fh)
            screens = [s for s in data.get("screens", []) if os.path.isfile(s)]
            good = sum(
                1
                for s in screens
                if not match_tips_confirm(s) and is_vs_ranking_screen(s)
            )
            partial = bool(data.get("partial"))
            print(
                "SUMMARY",
                data.get("workflow"),
                data.get("date"),
                "screens",
                len(screens),
                "good",
                good,
                "partial",
                partial,
                flush=True,
            )
            if partial or good < vsmod.MIN_VS_COMPLETE_SCREENS:
                complete = False
        try:
            stop_game()
        except Exception as exc:  # noqa: BLE001
            log(f"stop_game: {exc}")
    try:
        os.remove(PID_FILE)
    except OSError:
        pass
    print("DONE complete=" + str(complete), flush=True)
    return 0 if complete and manifests else 2


if __name__ == "__main__":
    raise SystemExit(main())
