#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Finish archive inside existing sheet + free Pi disk (no captures copy).

Uses dashboard.json.bak + ARCHIV JSON (previous run) to write _ARCHIV_* tabs,
then deletes runtime/captures and runtime/results under archive/.
"""
from __future__ import annotations

import json
import os
import shutil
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
PREFIX = "_ARCHIV_20261019_"
BASE_DIR = os.path.expanduser("~/lastwar")
ARCHIVE_DIR = os.path.join(BASE_DIR, "archive", "dawn_tracker_20261019_1212")
BAK = os.path.join(ARCHIVE_DIR, "dashboard.json.bak")
JSON_DUMP = os.path.join(ARCHIVE_DIR, f"dawn_tracker_ARCHIV_{STAMP}.json")
XLSX = os.path.join(ARCHIVE_DIR, f"dawn_tracker_ARCHIV_{STAMP}.xlsx")

CHUNK = 400


def _fmt_num(val) -> str:
    if val is None or val == "":
        return ""
    if isinstance(val, float) and val == int(val):
        val = int(val)
    if isinstance(val, int):
        return f"{val:,}".replace(",", ".")
    return str(val)


def grid_from_matrix_sheet(sheet: dict, with_summary: bool) -> list[list]:
    columns = list(sheet.get("columns") or [])
    if with_summary:
        header = ["Name", "Latest", "Weekly Avg"] + columns
    else:
        header = ["Name"] + columns
    rows_out = [header]
    for row in sheet.get("rows") or []:
        values = row.get("values") or {}
        line = [row.get("name") or ""]
        if with_summary:
            line.append(_fmt_num(row.get("latest")))
            line.append(_fmt_num(row.get("weekly_avg")))
        for col in columns:
            line.append(_fmt_num(values.get(col)))
        rows_out.append(line)
    return rows_out


def write_tab(title: str, rows: list[list]) -> None:
    if not rows:
        log(f"Skip empty: {title}")
        return
    cols = max(len(r) for r in rows)
    # pad
    padded = [list(r) + [""] * (cols - len(r)) for r in rows]
    sp = get_spreadsheet()
    try:
        ws = sp.worksheet(title)
        ws.clear()
    except Exception:
        ws = sp.add_worksheet(title=title, rows=max(len(padded) + 10, 50), cols=max(cols + 2, 10))
    # resize if needed
    try:
        if ws.row_count < len(padded) + 5:
            ws.resize(rows=len(padded) + 10, cols=max(cols + 2, ws.col_count))
    except Exception as e:
        log(f"resize warn {title}: {e}")
    for i in range(0, len(padded), CHUNK):
        chunk = padded[i : i + CHUNK]
        start = i + 1
        end = i + len(chunk)
        ws.update(chunk, f"A{start}", value_input_option="RAW")
        log(f"  {title}: rows {start}-{end}")
    log(f"Archiv-Tab geschrieben: {title} ({len(padded)} Zeilen)")


def main() -> int:
    if not os.path.isfile(BAK) or not os.path.isfile(JSON_DUMP):
        log(f"Fehlt BAK/JSON unter {ARCHIVE_DIR}")
        return 1

    bak = json.load(open(BAK, encoding="utf-8"))
    dump = json.load(open(JSON_DUMP, encoding="utf-8"))
    tabs = dump["tabs"]

    base_before = get_or_create_worksheet(MEMBERS_TAB).get_all_values()
    base_n = len(base_before) - 1
    log(f"Base vor Archiv-Tabs: {base_n}")

    # Rebuild VS/Kills/Donations from bak (JSON dump had empty tracker tabs)
    write_tab(PREFIX + "VS", grid_from_matrix_sheet(bak["sheets"]["vs"], True))
    write_tab(PREFIX + "Kills", grid_from_matrix_sheet(bak["sheets"]["kills"], False))
    write_tab(
        PREFIX + "Donations", grid_from_matrix_sheet(bak["sheets"]["donations"], True)
    )

    # Full snapshots from JSON dump (captured with data)
    for src, suffix in [
        ("Dashboard", "Dashboard"),
        ("THP", "THP"),
        ("Season - Mutual Assistance", "Season_MA"),
        ("Season - Clean Up", "Season_CU"),
        ("Season - Conquest", "Season_CQ"),
        ("Season - Defeat", "Season_DF"),
        ("VS Opponent", "VS_Opp"),
        ("VS Compare", "VS_Compare"),
        ("OCR Issues", "OCR_Issues"),
    ]:
        write_tab(PREFIX + suffix, tabs.get(src) or [])

    # Archiv meta note (row 1)
    ws = get_or_create_worksheet("Archiv", rows=50, cols=6)
    note = [
        STAMP,
        "Fresh start (in-sheet)",
        f"Tabs: {PREFIX}*",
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
            size = shutil.disk_usage(BASE_DIR)
            log(f"Lösche {path} …")
            shutil.rmtree(path)
            log(f"Gelöscht: {name}")
        else:
            log(f"Nicht vorhanden: {path}")
    # empty stub dirs not needed
    if os.path.isdir(runtime) and not os.listdir(runtime):
        os.rmdir(runtime)
        log("runtime/ entfernt")

    # Ensure live captures/results empty
    for name in ("captures", "results"):
        path = os.path.join(BASE_DIR, name)
        os.makedirs(path, exist_ok=True)
        leftover = [x for x in os.listdir(path) if not x.startswith(".")]
        if leftover:
            log(f"WARN live {name} nicht leer: {leftover[:5]}")
        else:
            log(f"Live {name}/ leer ✓")

    import subprocess

    export_rc = subprocess.call(
        [sys.executable, os.path.join(BASE_DIR, "scripts", "export_dashboard_json.py")],
        cwd=BASE_DIR,
    )
    if export_rc != 0:
        log(f"WARN export_dashboard_json exit {export_rc} — Dashboard-JSON manuell neu exportieren")

    meta = {
        "sheet_id": SHEET_ID,
        "archive_prefix": PREFIX,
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
