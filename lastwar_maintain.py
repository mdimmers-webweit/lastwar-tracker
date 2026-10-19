#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""
lastwar_maintain.py
Taegliche Tabellenpflege fuer den Last War Tracker.

Aufgaben:
  - Inaktive Member (Active = 0) nach "Archiv" verschieben
  - Inaktive aus "DawN - Base" und allen sichtbaren Arbeits-Tabs entfernen
  - "DawN - Base" ohne Leerzeilen kompakt neu schreiben
  - Abhaengige Auto-Tabs (Kills, Donations, VS, Saison, OCR Issues) neu aufbauen
  - Verwaiste Zeilen ohne Namen in ausgewaehlten Tabs entfernen
  - CS/DS-Master-Roster aus DawN - Base; DS-THP-Spalte aus THP-Tab
  - Missing-Entries-Zaehler; verwaister Dashboard-Tab einmalig entfernen
"""

import subprocess
import sys
import time
import traceback
from pathlib import Path

from src.analyze.base import (
    col_letter,
    get_or_create_worksheet,
    get_spreadsheet,
    log,
    sheet_name_match_key_expr as _name_match_key_expr,
)
from src.analyze.donations import rebuild_spende_sheet
from src.analyze.kills import rebuild_kills_sheet
from src.analyze.ocr_tools import rebuild_corrections_sheet, rebuild_ocr_issues_sheet
from src.analyze.season_contributions import rebuild_season_sheets
from src.analyze.thp_drive import ensure_ds_master_latest_thp
from src.analyze.vs import rebuild_vs_sheet

ARCHIVE_TAB = "Archiv"
BASE_TAB = "DawN - Base"
DASHBOARD_TAB = "Dashboard"
REMOVE_INACTIVE_SKIP_TABS = {
    ARCHIVE_TAB,
    "Name Corrections",
    "OCR Issues",
    "CS - Master",
    "DS - Master",
    "CS - History",
    "DS - History",
    "CS - Statistics",
    "DS - Statistics",
    "Events",
    "Train",
    "Responsibilities",
    "T1 - Squad",
    "THP",
    "Config",
}
ORPHAN_NAME_COL_BY_TAB = {
    "T1 - Squad": 1,
    "THP": 2,
}

CS_DS_MASTER_TABS = ("CS - Master", "DS - Master")
CS_DS_MASTER_HEADER = [
    "Name", "Role", "THP", "Preferred Team", "Preferred Slot",
    "Request", "Registered", "Played", "Comment",
]
CS_DS_MASTER_FORMULAS = [
    f'=FILTER(\'{BASE_TAB}\'!B2:B;\'{BASE_TAB}\'!B2:B<>"")',
    (
        f'=ARRAYFORMULA(IF(A2:A="";"";IFERROR(VLOOKUP(A2:A;'
        f'{{\'{BASE_TAB}\'!B:B\\\'{BASE_TAB}\'!A:A}};2;FALSE);"")))'
    ),
    "",
    "",
    "",
    '=ARRAYFORMULA(IF(A2:A="";"";"No"))',
    '=ARRAYFORMULA(IF(A2:A="";"";"No"))',
    "",
    "",
]


def _sheet_col(n: int) -> str:
    return col_letter(n)


def _load_base_rows():
    ws = get_or_create_worksheet(BASE_TAB)
    values = ws.get_all_values()
    max_cols = max((len(r) for r in values), default=3)
    return ws, values, max_cols


def _archive_and_remove_inactive() -> set[str]:
    base_ws, base_values, max_cols = _load_base_rows()
    header = base_values[0] if base_values else ["Role", "Name", "Active"]
    inactive_rows: list[tuple[int, list[str]]] = []
    inactive_names: set[str] = set()

    for idx, row in enumerate(base_values[1:], start=2):
        name = row[1].strip() if len(row) > 1 else ""
        active = row[2].strip() if len(row) > 2 else ""
        if name and active == "0":
            padded = row + [""] * (max_cols - len(row))
            inactive_rows.append((idx, padded))
            inactive_names.add(name)

    # Keine Inaktiven: Archiv nicht anfassen (clear() wuerde sonst Historie loeschen).
    if not inactive_rows:
        log("Archiv: keine inaktiven Member – unveraendert")
        return set()

    arch_ws = get_or_create_worksheet(
        ARCHIVE_TAB, rows=max(len(inactive_rows) + 10, 200), cols=max_cols + 2
    )
    archived_at = time.strftime("%Y-%m-%d %H:%M:%S")
    archive_rows = [["Source Row"] + header + ["Archived At"]]
    for idx, row in inactive_rows:
        archive_rows.append([str(idx)] + row + [archived_at])
    arch_ws.clear()
    arch_ws.update(
        values=archive_rows,
        range_name=f"A1:{_sheet_col(len(archive_rows[0]))}{len(archive_rows)}",
        value_input_option="RAW",
    )
    time.sleep(1)

    clear_row = [""] * max_cols
    updates = []
    for idx, _row in inactive_rows:
        updates.append({
            "range": f"A{idx}:{_sheet_col(max_cols)}{idx}",
            "values": [clear_row],
        })
    if updates:
        base_ws.batch_update(updates, value_input_option="RAW")
        time.sleep(1)

    sp = get_spreadsheet()
    for ws in sp.worksheets():
        if ws.title in REMOVE_INACTIVE_SKIP_TABS:
            continue
        values = ws.get_all_values()
        updates = []
        for r_idx, row in enumerate(values, start=1):
            for c_idx, cell in enumerate(row, start=1):
                if cell not in inactive_names:
                    continue
                updates.append({
                    "range": f"{_sheet_col(c_idx)}{r_idx}",
                    "values": [[""]],
                })
        if updates:
            ws.batch_update(updates, value_input_option="RAW")
            time.sleep(1)

    log(f"Archiv aktualisiert: {len(inactive_rows)} inaktive Member verschoben")
    return inactive_names


def _compact_base() -> None:
    ws, values, max_cols = _load_base_rows()
    kept = [values[0]] if values else [["Role", "Name", "Active"]]
    for row in values[1:]:
        name = row[1].strip() if len(row) > 1 else ""
        if name:
            kept.append(row + [""] * (max_cols - len(row)))

    used_rows = len(values)
    new_rows = len(kept)
    ws.update(
        values=kept,
        range_name=f"A1:{_sheet_col(max_cols)}{new_rows}",
        value_input_option="RAW",
    )
    if used_rows > new_rows:
        blanks = [[""] * max_cols for _ in range(used_rows - new_rows)]
        ws.update(
            values=blanks,
            range_name=f"A{new_rows + 1}:{_sheet_col(max_cols)}{used_rows}",
            value_input_option="RAW",
        )
    time.sleep(1)
    log(f"DawN - Base komprimiert: {new_rows - 1} aktive Member")


def _clear_orphan_rows() -> None:
    sp = get_spreadsheet()
    for tab, name_col_1based in ORPHAN_NAME_COL_BY_TAB.items():
        ws = sp.worksheet(tab)
        values = ws.get_all_values()
        max_cols = max((len(r) for r in values), default=name_col_1based)
        updates = []
        name_idx = name_col_1based - 1
        for r_idx, row in enumerate(values, start=1):
            if r_idx == 1:
                continue
            name = row[name_idx].strip() if len(row) > name_idx else ""
            rest = [c for i, c in enumerate(row) if i != name_idx and str(c).strip()]
            if not name and rest:
                updates.append({
                    "range": f"A{r_idx}:{_sheet_col(max_cols)}{r_idx}",
                    "values": [[""] * max_cols],
                })
        if updates:
            ws.batch_update(updates, value_input_option="RAW")
            time.sleep(1)
            log(f"{tab}: {len(updates)} verwaiste Zeilen geloescht")


def _rebuild_auto_tabs() -> None:
    rebuild_kills_sheet()
    rebuild_spende_sheet()
    rebuild_vs_sheet()
    rebuild_season_sheets()
    rebuild_ocr_issues_sheet()
    rebuild_corrections_sheet()


def _ensure_missing_entries() -> None:
    """Missing Entries: Anzahl Active ohne Treffer in T1 / THP / VS."""
    ws = get_or_create_worksheet("Missing Entries", rows=10, cols=4)
    headers = ["T1 - Squad", "THP", "VS"]

    def _miss(target_name_range: str) -> str:
        base_keys = _name_match_key_expr("'DawN - Base'!B2:B")
        target_keys = _name_match_key_expr(target_name_range)
        return (
            "=SUMPRODUCT(("
            "'DawN - Base'!C2:C=1)*"
            "ISNA(MATCH("
            f"{base_keys};"
            f"ARRAYFORMULA({target_keys});0))"
            ")"
        )

    formulas = [
        _miss("'T1 - Squad'!A:A"),
        _miss("THP!B:B"),
        _miss("VS!A:A"),
    ]
    ws.update(values=[headers], range_name="A1:C1", value_input_option="RAW")
    ws.update(values=[formulas], range_name="A2:C2", value_input_option="USER_ENTERED")
    ws.batch_clear(["D1:D2"])
    log("Missing Entries Formeln aktualisiert")


def _ensure_cs_ds_master_formulas() -> None:
    """CS/DS Master: Namen/Rollen aus DawN - Base (THP-Spalte separat via THP-Tab)."""
    sp = get_spreadsheet()
    for tab in CS_DS_MASTER_TABS:
        ws = sp.worksheet(tab)
        ws.batch_clear(["A2:I500"])
        time.sleep(0.5)
        ws.update(
            values=[CS_DS_MASTER_HEADER],
            range_name="A1:I1",
            value_input_option="RAW",
        )
        ws.update(
            values=[CS_DS_MASTER_FORMULAS],
            range_name="A2:I2",
            value_input_option="USER_ENTERED",
        )
        time.sleep(1)
        vals = ws.get("A2:C5")
        log(f"{tab} Roster-Formeln: sample {vals[:3]}")


def _delete_dashboard_tab() -> None:
    """Entfernt den live Dashboard-Tab (KPIs laufen ueber Export/Python, nicht Sheet)."""
    sp = get_spreadsheet()
    for ws in sp.worksheets():
        if ws.title != DASHBOARD_TAB:
            continue
        sp.del_worksheet(ws)
        log(f"Sheet-Tab „{DASHBOARD_TAB}“ geloescht")
        return
    log(f"Sheet-Tab „{DASHBOARD_TAB}“ nicht vorhanden")


def main() -> int:
    try:
        log("=== Maintain: Daily Sheet Cleanup ===")
        _archive_and_remove_inactive()
        _compact_base()
        _rebuild_auto_tabs()
        _clear_orphan_rows()
        _ensure_cs_ds_master_formulas()
        ensure_ds_master_latest_thp()
        _ensure_missing_entries()
        _delete_dashboard_tab()
        _export_and_deploy_dashboard()
        log("Maintain abgeschlossen ✓")
        return 0
    except Exception as exc:
        log(f"Maintain Fehler: {exc}")
        log(traceback.format_exc())
        return 1


def _export_and_deploy_dashboard() -> None:
    """Sheet → dashboard.json → Cloudflare Pages (/dashboard/)."""
    script = Path(__file__).resolve().parent / "scripts" / "deploy_dawn_dashboard.sh"
    if not script.is_file():
        log(f"Dashboard-Deploy fehlt: {script}")
        return
    log("Dashboard Export + Pages-Deploy …")
    result = subprocess.run(
        ["bash", str(script)],
        cwd=str(script.parent.parent),
        capture_output=True,
        text=True,
        timeout=600,
    )
    if result.stdout:
        for line in result.stdout.strip().splitlines()[-15:]:
            log(line)
    if result.returncode != 0:
        err = (result.stderr or result.stdout or "").strip()[-500:]
        log(f"Dashboard-Deploy Fehler (exit {result.returncode}): {err}")
        return
    log("Dashboard Deploy ✓")


if __name__ == "__main__":
    sys.exit(main())
