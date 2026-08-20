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
  - Dashboard-Formeln und Saisonaktivitaet aktualisieren
"""

import sys
import time
import traceback

from src.analyze.activity import (
    activity_formula,
    compute_vs_flags,
    ensure_legend,
    ensure_vs_flag_formatting,
    load_vs_week,
    saisonactivity_formula,
    vs_helper_rows,
)
from src.analyze.base import (
    col_letter,
    get_or_create_worksheet,
    get_spreadsheet,
    log,
    name_key,
    set_column_widths,
)
from src.analyze.donations import rebuild_spende_sheet
from src.analyze.kills import rebuild_kills_sheet
from src.analyze.ocr_tools import rebuild_corrections_sheet, rebuild_ocr_issues_sheet
from src.analyze.season_contributions import rebuild_season_sheets, rename_legacy_season_tabs
from src.analyze.thp_drive import ensure_ds_master_latest_thp
from src.analyze.vs import rebuild_vs_sheet

ARCHIVE_TAB = "Archiv"
BASE_TAB = "DawN - Base"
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
    '=FILTER(Dashboard!B2:B;Dashboard!B2:B<>"")',
    '=ARRAYFORMULA(IF(A2:A="";"";IFERROR(VLOOKUP(A2:A;{Dashboard!B:B\\Dashboard!A:A};2;FALSE);"")))',
    '=ARRAYFORMULA(IF(A2:A="";"";IFERROR(VLOOKUP(A2:A;Dashboard!B:E;4;FALSE);"")))',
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


def _refresh_dashboard() -> None:
    rename_legacy_season_tabs()
    ws = get_or_create_worksheet("Dashboard")
    values = ws.get_all_values()
    ensure_legend(ws)
    vs_week = load_vs_week()
    ws.update(
        values=vs_helper_rows(vs_week),
        range_name="P1:Q6",
        value_input_option="USER_ENTERED",
    )
    vs_flags = compute_vs_flags()
    updates = []
    for r in range(2, len(values) + 1):
        name = values[r - 1][1].strip() if len(values[r - 1]) > 1 else ""
        if not name:
            continue
        t1_formula = (
            f'=IFNA(INDEX(\'T1 - Squad\'!$C$2:$ZZ$1003;'
            f'MATCH(LOWER(REGEXREPLACE($B{r};"[^a-zA-Z0-9]";""));'
            f'ARRAYFORMULA(LOWER(REGEXREPLACE(\'T1 - Squad\'!$A$2:$A$1003;"[^a-zA-Z0-9]";"")));0);'
            f'MATCH(2;1/(\'T1 - Squad\'!$C$1:$ZZ$1<>"")));"")'
        )
        thp_formula = (
            f'=IFNA(INDEX(THP!$C$2:$ZZ$997;'
            f'MATCH(LOWER(REGEXREPLACE($B{r};"[^a-zA-Z0-9]";""));'
            f'ARRAYFORMULA(LOWER(REGEXREPLACE(THP!$B$2:$B$997;"[^a-zA-Z0-9]";"")));0);'
            f'MATCH(2;1/(THP!$C$1:$ZZ$1<>"")));"")'
        )
        donations_formula = (
            f'=IFNA(INDEX(Donations!$B$2:$AAU$995;'
            f'MATCH(LOWER(REGEXREPLACE($B{r};"[^a-zA-Z0-9]";""));'
            f'ARRAYFORMULA(LOWER(REGEXREPLACE(Donations!$A$2:$A$995;"[^a-zA-Z0-9]";"")));0);1);"")'
        )
        kills_formula = (
            f'=IFERROR(TEXT((INDEX(FILTER(Kills!B:ZZ;Kills!A:A=B{r});1;MATCH(2;1/(Kills!B$1:ZZ$1<>"")))-'
            f'INDEX(FILTER(Kills!B:ZZ;Kills!A:A=B{r});1;MATCH(2;1/(Kills!B$1:ZZ$1<>""))-1))/'
            f'INDEX(FILTER(Kills!B:ZZ;Kills!A:A=B{r});1;MATCH(2;1/(Kills!B$1:ZZ$1<>""))-1);'
            '"+0,0%;-0,0%;0,0%");"")'
        )
        mk = name_key(name)
        flag_val = vs_flags.get(mk, "") if mk else ""
        updates.append({
            "range": f"D{r}:G{r}",
            "values": [[t1_formula, thp_formula, donations_formula, kills_formula]],
        })
        updates.append({
            "range": f"K{r}:M{r}",
            "values": [[saisonactivity_formula(r), activity_formula(r), flag_val]],
        })
    if updates:
        ws.batch_update(updates, value_input_option="USER_ENTERED")
        time.sleep(1)
    ws.update(
        values=[["Season Activity", "Activity", "VS Flag"]],
        range_name="K1:M1",
        value_input_option="USER_ENTERED",
    )
    set_column_widths(ws, [90, 180, 70, 90, 110, 90, 80, 80, 80, 80, 110, 110, 100])
    ensure_vs_flag_formatting(ws, len(values))
    try:
        get_spreadsheet().batch_update({"requests": [{
            "repeatCell": {
                "range": {
                    "sheetId": ws._properties["sheetId"],
                    "startRowIndex": 1,
                    "endRowIndex": len(values),
                    "startColumnIndex": 10,
                    "endColumnIndex": 12,
                },
                "cell": {"userEnteredFormat": {
                    "numberFormat": {"type": "PERCENT", "pattern": "0.0%"},
                }},
                "fields": "userEnteredFormat.numberFormat",
            }
        }]})
    except Exception as exc:
        log(f"Dashboard Prozentformat fehlgeschlagen: {exc}")
    log("Dashboard formulas including Season Activity and Activity updated")


def restore_cs_ds_master() -> None:
    """Rebuild CS/DS Master array formulas after spill damage from maintain."""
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
        log(f"{tab} restored: sample names {vals[:3]}")
    ensure_ds_master_latest_thp()


def main() -> int:
    try:
        log("=== Maintain: Daily Sheet Cleanup ===")
        _archive_and_remove_inactive()
        _compact_base()
        _rebuild_auto_tabs()
        _clear_orphan_rows()
        _refresh_dashboard()
        ensure_ds_master_latest_thp()
        log("Maintain abgeschlossen ✓")
        return 0
    except Exception as exc:
        log(f"Maintain Fehler: {exc}")
        log(traceback.format_exc())
        return 1


if __name__ == "__main__":
    sys.exit(main())
