#!/usr/bin/env python3
import json, os, sys
sys.path.insert(0, "/home/admin/lastwar")
os.chdir("/home/admin/lastwar")
os.environ["LASTWAR_VS_ONLY_DATE"] = "2026-10-12"
from src.capture.base import adb_verbinden, file_lock, LOCK_FILE, log, stop_game, match_tips_confirm
import src.capture.vs as vsmod
from src.capture.vs import is_vs_ranking_screen
vsmod.MAX_CAPTURE_ATTEMPTS = 8

def main():
    if not adb_verbinden():
        return 1
    with open("/tmp/vs_mon_exclusive.pid","w") as f: f.write(str(os.getpid()))
    with file_lock(LOCK_FILE):
        manifests = vsmod.capture_vs(restart=True)
        log(f"VS Mon fertig: {len(manifests)} Manifeste")
        complete=True
        for m in manifests:
            print("MANIFEST", m, flush=True)
            d=json.load(open(m,encoding="utf-8"))
            screens=[s for s in d.get("screens",[]) if os.path.isfile(s)]
            good=sum(1 for s in screens if not match_tips_confirm(s) and is_vs_ranking_screen(s))
            partial=bool(d.get("partial"))
            print("SUMMARY", d.get("workflow"), d.get("date"), "screens", len(screens), "good", good, "partial", partial, flush=True)
            if partial or good < vsmod.MIN_VS_COMPLETE_SCREENS:
                complete=False
        try: stop_game()
        except Exception as e: log(f"stop_game: {e}")
    print("DONE complete="+str(complete), flush=True)
    return 0 if complete and manifests else 2
if __name__ == "__main__":
    raise SystemExit(main())
