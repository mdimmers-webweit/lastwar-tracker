#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Finish archive on Pi disk + free runtime (no captures copy).

IMPORTANT: Do NOT create in-sheet _ARCHIV_* tabs. Archive lives under
~/lastwar/archive/ (xlsx+json). In-sheet Archiv tabs were undesired and
made cleanup pointless (SA Drive quota=0 → export locally only).

Uses dashboard.json.bak + ARCHIV JSON for verification notes on the existing
"Archiv" meta tab only, then deletes runtime/captures and results under archive/.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from datetime import datetime
from zoneinfo import ZoneInfo

from src.analyze.base import (
    MEMBERS_TAB,
    SHEET_ID,
    get_or_create_worksheet,
    get_spreadsheet,
    log,
)

BERLIN = ZoneInfo("Europe/Berlin")
STAMP = "2026-10-19"
BASE_DIR = os.path.expanduser("~/lastwar")
ARCHIVE_DIR = os.path.join(BASE_DIR, "archive", "dawn_tracker_20261019_1212")
BAK = os.path.join(ARCHIVE_DIR, "dashboard.json.bak")
JSON_DUMP = os.path.join(ARCHIVE_DIR, f"dawn_tracker_ARCHIV_{STAMP}.json")
XLSX = os.path.join(ARCHIVE_DIR, f"dawn_tracker_ARCHIV_{STAMP}.xlsx")


def main() -> int:
    if not os.path.isfile(BAK) or not os.path.isfile(JSON_DUMP):
        log(f"Fehlt BAK/JSON unter {ARCHIVE_DIR}")
        return 1

    # Validate archive artifacts exist (xlsx/json/bak on Pi — no in-sheet copies).
    bak = json.load(open(BAK, encoding="utf-8"))
    dump = json.load(open(JSON_DUMP, encoding="utf-8"))
    log(
        f"Pi-Archiv OK: bak sheets={list((bak.get('sheets') or {}).keys())} "
        f"json tabs={len(dump.get('tabs') or {})}"
    )

    base_before = get_or_create_worksheet(MEMBERS_TAB).get_all_values()
    base_n = len(base_before) - 1
    log(f"Base vor Archiv-Finish: {base_n}")

    # Archiv meta note on existing "Archiv" tab only — never add _ARCHIV_* worksheets
    ws = get_or_create_worksheet("Archiv", rows=50, cols=6)
    note = [
        STAMP,
        "Fresh start (Pi archive only)",
        "NO in-sheet _ARCHIV_* tabs",
        f"Pi: {ARCHIVE_DIR} (xlsx+json, KEIN captures)",
        "Captures/results gelöscht nach Archiv",
        datetime.now(BERLIN).isoformat(timespec="seconds"),
    ]
    existing = ws.get_all_values()
    if existing:
        ws.insert_rows([note], row=1)
    else:
        ws.update(
            [["Datum", "Aktion", "Tabs", "Pi", "Runtime", "TS"], note],
            "A1",
            value_input_option="RAW",
        )
    log("Archiv-Tab aktualisiert")

    base_after = get_or_create_worksheet(MEMBERS_TAB).get_all_values()
    if len(base_after) - 1 != base_n:
        log(f"FEHLER Base: {base_n} → {len(base_after)-1}")
        return 1

    # Live tracker tabs must stay headers-only
    for title in ["VS", "Kills", "Donations"]:
        live = get_spreadsheet().worksheet(title).get_all_values()
        log(f"Live {title}: {len(live)} Zeilen {live[:1]}")

    # FREE DISK: delete captures + results under archive (no 2x, no keep)
    runtime = os.path.join(ARCHIVE_DIR, "runtime")
    for name in ("captures", "results"):
        path = os.path.join(runtime, name)
        if os.path.isdir(path):
            log(f"Lösche {path} …")
            shutil.rmtree(path)
            log(f"Gelöscht: {name}")
        else:
            log(f"Nicht vorhanden: {path}")
    if os.path.isdir(runtime) and not os.listdir(runtime):
        os.rmdir(runtime)
        log("runtime/ entfernt")

    for name in ("captures", "results"):
        path = os.path.join(BASE_DIR, name)
        os.makedirs(path, exist_ok=True)
        leftover = [x for x in os.listdir(path) if not x.startswith(".")]
        if leftover:
            log(f"WARN live {name} nicht leer: {leftover[:5]}")
        else:
            log(f"Live {name}/ leer ✓")

    export_rc = subprocess.call(
        [sys.executable, os.path.join(BASE_DIR, "scripts", "export_dashboard_json.py")],
        cwd=BASE_DIR,
    )
    if export_rc != 0:
        log(f"WARN export_dashboard_json exit {export_rc} — Dashboard-JSON manuell neu exportieren")

    meta = {
        "sheet_id": SHEET_ID,
        "archive_mode": "pi_xlsx_json_only",
        "members_kept": base_n,
        "pi_archive": ARCHIVE_DIR,
        "xlsx_kept": os.path.isfile(XLSX),
        "json_kept": os.path.isfile(JSON_DUMP),
        "bak_kept": os.path.isfile(BAK),
    }
    with open(os.path.join(ARCHIVE_DIR, "MANIFEST.json"), "w", encoding="utf-8") as f:
        json.dump(meta, f, indent=2, ensure_ascii=False)
    log(f"DONE {json.dumps(meta)}")
    print(json.dumps(meta, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
