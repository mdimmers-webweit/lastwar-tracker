#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""
lastwar_analyze.py
Analyze-Management.

Modi:
  --mode members   Members Sheet (aus Kills-OCR)
  --mode kills     OCR + Kills Sheet
  --mode season    OCR + Saisonbeitrags-Tabs
  --mode thp       DS-THP aus Google Drive (neue KW)
  --mode all       Alles außer thp (Standard)
"""

import argparse
import sys
import traceback

from src.analyze.base import log


def main() -> int:
    p = argparse.ArgumentParser(description="Last War Analyze")
    p.add_argument(
        "--mode",
        choices=[
            "members", "kills", "donations", "vs", "season",
            "thp", "ocr-issues", "sync-corrections", "all",
        ],
        default="all",
    )
    p.add_argument(
        "--week",
        type=int,
        action="append",
        dest="weeks",
        help="Nur für --mode thp: ISO-KW (mehrfach möglich)",
    )
    p.add_argument(
        "--force",
        action="store_true",
        help="OCR-Cache für --mode thp ignorieren",
    )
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

        if args.mode == "thp":
            from src.analyze.thp_drive import rebuild_thp_from_drive
            log("=== Analyze: THP (Drive DS-THP-KW) ===")
            rebuild_thp_from_drive(weeks=args.weeks, force=args.force)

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
