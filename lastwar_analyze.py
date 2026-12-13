#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""
lastwar_analyze.py
Analyze-Management.

Modi:
  --mode members   Members Sheet (aus Kills-OCR)
  --mode kills     OCR + Kills Sheet
  --mode season    OCR + Saisonbeitrags-Tabs
  --mode presence  Last-Online + Allianzgeschenk OCR
  --mode thp       DS-THP aus Google Drive (neue KW)
  --mode all       Alles außer thp (Standard; inkl. presence)
"""

import argparse
import subprocess
import sys
import traceback
from pathlib import Path

from src.analyze.base import log


def _export_and_deploy_dashboard() -> int:
    """Sheet-Snapshot nach Pages (/dashboard/) — nach Sheet-Updates. Exit-Code des Deploys."""
    script = Path(__file__).resolve().parent / "scripts" / "deploy_dawn_dashboard.sh"
    if not script.is_file():
        log(f"Dashboard-Deploy fehlt: {script}")
        return 1
    log("Dashboard Export + Pages-Deploy …")
    result = subprocess.run(
        ["bash", str(script)],
        cwd=str(script.parent.parent),
        capture_output=True,
        text=True,
        timeout=900,
    )
    if result.stdout:
        for line in result.stdout.strip().splitlines()[-12:]:
            log(line)
    if result.returncode != 0:
        err = (result.stderr or result.stdout or "").strip()[-500:]
        log(f"Dashboard-Deploy Fehler (exit {result.returncode}): {err}")
        return result.returncode
    log("Dashboard Deploy ✓")
    return 0


def _verify_roster_completeness() -> int:
    """OCR names vs Base Active; pass/fail on missing names only (no headcount target)."""
    script = Path(__file__).resolve().parent / "scripts" / "verify_roster_completeness.py"
    if not script.is_file():
        log(f"Roster-Check fehlt: {script}")
        return 1
    log("=== Analyze: Roster Completeness ===")
    result = subprocess.run(
        [sys.executable, str(script)],
        cwd=str(script.parent.parent),
        capture_output=True,
        text=True,
        timeout=420,
    )
    for stream in (result.stdout, result.stderr):
        if not stream:
            continue
        for line in stream.strip().splitlines():
            log(line)
    return result.returncode


def main() -> int:
    p = argparse.ArgumentParser(description="Last War Analyze")
    p.add_argument(
        "--mode",
        choices=[
            "members", "kills", "donations", "vs", "season", "presence",
            "thp", "ocr-issues", "sync-corrections", "roster", "all",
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

        if args.mode in ("presence", "all"):
            from src.analyze.presence import rebuild_presence_results
            log("=== Analyze: Presence (Last-Online + Geschenke) ===")
            rebuild_presence_results()

        if args.mode == "thp":
            from src.analyze.thp_drive import rebuild_thp_from_drive
            log("=== Analyze: THP (Drive DS-THP-KW) ===")
            rebuild_thp_from_drive(weeks=args.weeks, force=args.force)
            if _export_and_deploy_dashboard() != 0:
                return 1

        if args.mode in ("ocr-issues", "all"):
            from src.analyze.ocr_tools import rebuild_ocr_issues_sheet, rebuild_corrections_sheet
            log("=== Analyze: OCR Issues ===")
            rebuild_ocr_issues_sheet()
            rebuild_corrections_sheet()

        if args.mode == "sync-corrections":
            from src.analyze.ocr_tools import sync_corrections_from_sheet
            log("=== Sync: Name Corrections ===")
            sync_corrections_from_sheet()

        if args.mode == "roster":
            return _verify_roster_completeness()

        # After members / name-bearing OCR rebuilds: completeness before "done".
        if args.mode in ("members", "donations", "vs", "kills", "all"):
            rc = _verify_roster_completeness()
            if rc != 0:
                return rc

        # Nacht-Analyze (all): Deploy kommt über Maintain (~05:40).
        # Einzelmodi außer thp: kein Deploy (Maintain/THP decken ab).
        return 0

    except Exception as e:
        log(f"Fehler: {e}")
        log(traceback.format_exc())
        return 1


if __name__ == "__main__":
    sys.exit(main())
