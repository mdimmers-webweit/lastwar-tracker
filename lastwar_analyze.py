#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""
lastwar_analyze.py
Analyze-Management.

Modi:
  --mode members   Members Sheet (aus Kills-OCR)
  --mode kills     OCR + Kills Sheet
  --mode season    OCR + Saisonbeitrags-Tabs
  --mode all       Alles (Standard)
"""

import argparse
import sys
import traceback

from src.analyze.base import log


def main() -> int:
    p = argparse.ArgumentParser(description="Last War Analyze")
    p.add_argument("--mode", choices=["members", "kills", "donations", "vs", "season", "ocr-issues", "sync-corrections", "all"], default="all")
    args = p.parse_args()

    try:
        if args.mode in ("members", "all"):
            from src.analyze.members import rebuild_members_sheet
            log("=== Analyze: Members ===")
            rebuild_members_sheet()

        if args.mode in ("kills", "all"):
            from src.analyze.kills import rebuild_kills_sheet
            log("=== Analyze: Kills ===")
            rebuild_kills_sheet()

        if args.mode in ("donations", "all"):
            from src.analyze.donations import rebuild_spende_sheet
            log("=== Analyze: Spende ===")
            rebuild_spende_sheet()

        if args.mode in ("vs", "all"):
            from src.analyze.vs import rebuild_vs_sheet
            log("=== Analyze: VS ===")
            rebuild_vs_sheet()

        if args.mode in ("season", "all"):
            from src.analyze.season_contributions import rebuild_season_sheets
            log("=== Analyze: Saisonbeiträge ===")
            rebuild_season_sheets()

        if args.mode in ("ocr-issues", "all"):
            from src.analyze.ocr_tools import rebuild_ocr_issues_sheet, rebuild_corrections_sheet
            log("=== Analyze: OCR Issues ===")
            rebuild_ocr_issues_sheet()
            rebuild_corrections_sheet()

        if args.mode == "sync-corrections":
            from src.analyze.ocr_tools import sync_corrections_from_sheet
            log("=== Sync: Name Corrections ===")
            sync_corrections_from_sheet()

        return 0

    except Exception as e:
        log(f"Fehler: {e}")
        log(traceback.format_exc())
        return 1


if __name__ == "__main__":
    sys.exit(main())
