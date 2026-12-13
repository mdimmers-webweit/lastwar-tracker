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
  - Roster-Completeness: OCR-Namen vs DawN - Base Active (kein Headcount-Ziel;
    scripts/verify_roster_completeness.py)
"""

from __future__ import annotations

import json
import subprocess
import sys
import time
import traceback
from pathlib import Path

from src.analyze.base import (
    col_letter,
    get_or_create_worksheet,
    get_spreadsheet,
    load_name_corrections,
    log,
    name_key,
    resolve_ocr_name,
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
# Archive layout (unchanged): Name | Role | THP | Preferred Team | Preferred Slot |
# Request | Registered | Played | Comment. Do NOT invent Role|Name or other orders.
CS_DS_MASTER_HEADER = [
    "Name", "Role", "THP", "Preferred Team", "Preferred Slot",
    "Request", "Registered", "Played", "Comment",
]
# HARD SAFETY for CS/DS Master:
# - Never batch_clear A2:I / D2:I.
# - Never overwrite non-empty D–I prefs.
# - Never install FILTER/ARRAYFORMULA on A/B (archive used static names; FILTER
#   reorders/reinvents roster and misaligns row-tied prefs).
# - Never rewrite Request/Registered with "No".
# - Active in Base is text "1" — compare as string, not number.
# Historical dropdown lists (trailing space on "Team B " is intentional / live).
# DS slots are stored as "09:00" (leading zero); CS uses "9:00".
CS_MASTER_VALIDATIONS = {
    "D": ["Team A", "Team B "],
    "E": ["9:00", "18:00", "23:00", "12:00"],
    "F": ["Yes", "No"],
    "G": ["Yes", "No"],
    "H": ["Yes", "No"],
}
DS_MASTER_VALIDATIONS = {
    "D": ["Team A", "Team B "],
    "E": ["09:00", "18:00"],
    "F": ["Yes", "No"],
    "G": ["Yes", "No"],
    "H": ["Yes", "No"],
}
CS_DS_VALIDATIONS_BY_TAB = {
    "CS - Master": CS_MASTER_VALIDATIONS,
    "DS - Master": DS_MASTER_VALIDATIONS,
}
# Value → cell colors (chip option colors are not writable via Sheets API;
# conditional formatting restores the colored look on filled cells).
# Slot colors match the live CS dropdown palette (screenshot 2026-10-19).
def _hex_rgb(hex_color: str) -> dict[str, float]:
    h = hex_color.lstrip("#")
    return {
        "red": int(h[0:2], 16) / 255.0,
        "green": int(h[2:4], 16) / 255.0,
        "blue": int(h[4:6], 16) / 255.0,
    }


CS_DS_VALUE_FORMATS: dict[str, dict[str, str]] = {
    "Team A": {"bg": "#9FC5E8"},
    "Team B ": {"bg": "#B7E0A3"},
    "9:00": {"bg": "#D9EAD3", "fg": "#38761D"},
    "09:00": {"bg": "#D9EAD3", "fg": "#38761D"},
    "18:00": {"bg": "#CFE2F3", "fg": "#0B5394"},
    "23:00": {"bg": "#980000", "fg": "#FFFFFF"},
    "12:00": {"bg": "#8E7CC3", "fg": "#FFFFFF"},
    "Yes": {"bg": "#B7E0A3"},
    "No": {"bg": "#EA9999"},
}
ARCHIVE_JSON_CS_DS = (
    Path(__file__).resolve().parent
    / "archive"
    / "dawn_tracker_20261019_1211"
    / "dawn_tracker_ARCHIV_2026-10-19.json"
)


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


def _cs_ds_live_names(ws) -> list[str]:
    """A-column names, skipping formula errors / blanks."""
    bad = {"#N/A", "#REF!", "#VALUE!", "#ERROR!"}
    return [
        r[0].strip()
        for r in (ws.get("A2:A300") or [])
        if r and str(r[0]).strip() and str(r[0]).strip() not in bad
    ]


def _base_active_name_roles() -> list[tuple[str, str]]:
    """DawN - Base Active members as (Name, Role) in sheet order."""
    _ws, values, _max_cols = _load_base_rows()
    out: list[tuple[str, str]] = []
    for row in values[1:]:
        role = row[0].strip() if len(row) > 0 else ""
        name = row[1].strip() if len(row) > 1 else ""
        active = row[2].strip() if len(row) > 2 else ""
        if name and active == "1":
            out.append((name, role))
    return out


def _col_index(col: str) -> int:
    return ord(col.upper()) - ord("A")


def _cs_ds_validation_lists_match(existing: dict | None, expected: list[str]) -> bool:
    if not existing:
        return False
    cond = existing.get("condition") or {}
    if cond.get("type") != "ONE_OF_LIST":
        return False
    got = [v.get("userEnteredValue", "") for v in cond.get("values") or []]
    return got == list(expected)


def _apply_cs_ds_validations(ws, tab: str, last_row: int) -> None:
    """Set D–H dropdowns for rows 2..last_row (+buffer). Values untouched.

    When a seed cell already has the correct list, copyPaste PASTE_DATA_VALIDATION
    so chip display / option colors (not exposed by the API) are preserved.
    Otherwise fall back to setDataValidation (list + showCustomUi only).
    """
    end = max(last_row, 2) + 5
    rules = CS_DS_VALIDATIONS_BY_TAB[tab]
    sheet_id = ws.id
    sp = get_spreadsheet()

    # Sample row-2 validations for copyPaste decisions.
    sample_resp = sp.client.request(
        "get",
        f"https://sheets.googleapis.com/v4/spreadsheets/{sp.id}"
        f"?includeGridData=true&ranges={tab.replace(' ', '%20')}!D2:H2"
        f"&fields=sheets(data(rowData(values(dataValidation))))",
    )
    sample_vals = (
        sample_resp.json()
        .get("sheets", [{}])[0]
        .get("data", [{}])[0]
        .get("rowData", [{}])[0]
        .get("values", [])
    )

    requests: list[dict] = []
    for col, values in rules.items():
        col_idx = _col_index(col)
        sample_dv = None
        if col_idx - 3 < len(sample_vals):  # D2 is index 0 in D2:H2
            sample_dv = sample_vals[col_idx - 3].get("dataValidation")
        dest = {
            "sheetId": sheet_id,
            "startRowIndex": 1,
            "endRowIndex": end,
            "startColumnIndex": col_idx,
            "endColumnIndex": col_idx + 1,
        }
        if _cs_ds_validation_lists_match(sample_dv, values):
            # Propagate existing rule (keeps chip UI / option colors if present).
            requests.append({
                "copyPaste": {
                    "source": {
                        "sheetId": sheet_id,
                        "startRowIndex": 1,
                        "endRowIndex": 2,
                        "startColumnIndex": col_idx,
                        "endColumnIndex": col_idx + 1,
                    },
                    "destination": dest,
                    "pasteType": "PASTE_DATA_VALIDATION",
                    "pasteOrientation": "NORMAL",
                }
            })
        else:
            requests.append({
                "setDataValidation": {
                    "range": dest,
                    "rule": {
                        "condition": {
                            "type": "ONE_OF_LIST",
                            "values": [{"userEnteredValue": v} for v in values],
                        },
                        "strict": False,
                        "showCustomUi": True,
                    },
                }
            })

    if requests:
        sp.batch_update({"requests": requests})
        time.sleep(0.5)
    log(f"{tab} data validations D–H ensured for rows 2–{end}")


def _apply_cs_ds_conditional_formats(ws, tab: str, last_row: int) -> None:
    """Color D–H by value (Team / Slot / Yes|No). Pref cell values untouched."""
    end = max(last_row, 2) + 5
    sheet_id = ws.id
    sp = get_spreadsheet()
    rules = CS_DS_VALIDATIONS_BY_TAB[tab]

    # Delete all existing CF on this sheet, then rebuild (CS/DS Master only
    # use value-color rules; archive never had other CF here).
    meta = sp.fetch_sheet_metadata()
    delete_reqs: list[dict] = []
    for sheet in meta.get("sheets", []):
        if sheet.get("properties", {}).get("sheetId") != sheet_id:
            continue
        n = len(sheet.get("conditionalFormats") or [])
        for idx in range(n - 1, -1, -1):
            delete_reqs.append({
                "deleteConditionalFormatRule": {
                    "sheetId": sheet_id,
                    "index": idx,
                }
            })

    add_reqs: list[dict] = []
    # Column → values that get a color rule on that column only.
    col_values: dict[str, list[str]] = {
        "D": [v for v in rules["D"] if v in CS_DS_VALUE_FORMATS],
        "E": [v for v in rules["E"] if v in CS_DS_VALUE_FORMATS],
        "F": ["Yes", "No"],
        "G": ["Yes", "No"],
        "H": ["Yes", "No"],
    }
    # DS may still have legacy "9:00" cells; color those too.
    if tab == "DS - Master" and "9:00" not in col_values["E"]:
        col_values["E"] = list(col_values["E"]) + ["9:00"]

    for col, values in col_values.items():
        col_idx = _col_index(col)
        rng = {
            "sheetId": sheet_id,
            "startRowIndex": 1,
            "endRowIndex": end,
            "startColumnIndex": col_idx,
            "endColumnIndex": col_idx + 1,
        }
        for value in values:
            fmt_def = CS_DS_VALUE_FORMATS.get(value)
            if not fmt_def:
                continue
            cell_format: dict = {
                "backgroundColor": _hex_rgb(fmt_def["bg"]),
            }
            if fg := fmt_def.get("fg"):
                cell_format["textFormat"] = {
                    "foregroundColor": _hex_rgb(fg),
                }
            add_reqs.append({
                "addConditionalFormatRule": {
                    "index": len(add_reqs),
                    "rule": {
                        "ranges": [rng],
                        "booleanRule": {
                            "condition": {
                                "type": "TEXT_EQ",
                                "values": [{"userEnteredValue": value}],
                            },
                            "format": cell_format,
                        },
                    },
                }
            })

    batch = delete_reqs + add_reqs
    if batch:
        # Sheets API allows limited requests per call; chunk if needed.
        for i in range(0, len(batch), 40):
            sp.batch_update({"requests": batch[i : i + 40]})
            time.sleep(0.4)
    log(f"{tab} conditional formats D–H applied ({len(add_reqs)} rules, rows 2–{end})")


def _pad9(row: list) -> list[str]:
    padded = list(row) + [""] * (9 - len(row))
    return ["" if c is None else str(c) for c in padded[:9]]


def _archive_rows_by_name(
    archived_rows: list[list],
    corrections: dict[str, str],
) -> dict[str, list[str]]:
    """Map raw / canonical / name_key → full A–I archive row (prefer non-empty prefs)."""
    by_name: dict[str, list[str]] = {}

    def _put(key: str, full: list[str]) -> None:
        if not key:
            return
        prev = by_name.get(key)
        if prev is None or (
            any(str(c).strip() for c in full[3:9])
            and not any(str(c).strip() for c in prev[3:9])
        ):
            by_name[key] = full

    for row in archived_rows[1:]:
        name = (row[0] if row else "").strip()
        if not name:
            continue
        full = _pad9(row)
        canon = resolve_ocr_name(name, corrections)
        for key in (name, canon, name_key(name), name_key(canon)):
            _put(key, full)
    return by_name


def _lookup_archive_row(
    live_name: str,
    by_name: dict[str, list[str]],
    corrections: dict[str, str],
) -> list[str] | None:
    canon = resolve_ocr_name(live_name, corrections)
    for key in (live_name, canon, name_key(live_name), name_key(canon)):
        if key in by_name:
            return by_name[key]
    return None


def restore_cs_ds_masters_from_archive(archive_json: Path | None = None) -> None:
    """Literal CS/DS Master restore from ARCHIV JSON + append new Active names.

    - Header and D–I prefs match archive layout/values (Name|Role|…, not reinvented).
    - Roster = current DawN - Base Active order (live Name + Role).
    - Veterans: archive THP + Preferred Team…Comment copied 1:1 by name match.
    - New Actives (not in archive): empty C–I, same dropdowns as neighbors.
    - Static A/B values only — no FILTER on Name/Role.
    - DS THP formula is re-applied afterwards via ensure_ds_master_latest_thp.
    """
    path = archive_json or ARCHIVE_JSON_CS_DS
    if not path.is_file():
        raise FileNotFoundError(f"CS/DS archive missing: {path}")
    payload = json.loads(path.read_text(encoding="utf-8"))
    tabs = payload.get("tabs") or {}
    corrections = load_name_corrections()
    active = _base_active_name_roles()
    sp = get_spreadsheet()

    for tab in CS_DS_MASTER_TABS:
        archived = tabs.get(tab)
        if not archived or len(archived) < 1:
            log(f"{tab}: keine Archiv-Daten in {path.name}")
            continue
        arch_header = _pad9(archived[0])
        if arch_header[:9] != CS_DS_MASTER_HEADER:
            log(
                f"{tab}: Archiv-Header weicht ab — restore aborted "
                f"(arch={arch_header[:9]})"
            )
            continue
        by_name = _archive_rows_by_name(archived, corrections)
        rows_out: list[list[str]] = [list(CS_DS_MASTER_HEADER)]
        from_arch = 0
        new_names: list[str] = []
        for name, role in active:
            arch_row = _lookup_archive_row(name, by_name, corrections)
            if arch_row is not None:
                # Live Name/Role (renames); archive C–I (THP + prefs) 1:1.
                rows_out.append([name, role] + arch_row[2:9])
                from_arch += 1
            else:
                rows_out.append([name, role, "", "", "", "", "", "", ""])
                new_names.append(name)

        ws = sp.worksheet(tab)
        # Clear old FILTER spill / stale rows below, then write static block.
        clear_to = max(len(rows_out) + 20, 120)
        ws.batch_clear([f"A1:I{clear_to}"])
        time.sleep(1)
        ws.update(
            values=rows_out,
            range_name=f"A1:I{len(rows_out)}",
            value_input_option="RAW",
        )
        time.sleep(1)
        _apply_cs_ds_validations(ws, tab, last_row=len(rows_out))
        _apply_cs_ds_conditional_formats(ws, tab, last_row=len(rows_out))
        log(
            f"{tab} restored from {path.parent.name}: "
            f"active={len(active)}, from_archive={from_arch}, "
            f"new={new_names}"
        )
    # Keep archive THP values static after restore. maintain may refresh DS THP
    # later via ensure_ds_master_latest_thp — do not scramble prefs here.


# Back-compat alias for one-off callers.
restore_cs_ds_master_prefs = restore_cs_ds_masters_from_archive


def _ensure_cs_ds_master_roster() -> None:
    """Append missing Active names; never scramble columns or clear prefs.

    Does NOT install FILTER on A/B. Does NOT rewrite D–I. Header stays
    Name|Role|… as in archive. New rows get empty prefs + dropdowns.
    """
    active = _base_active_name_roles()
    active_by_key = {name_key(n): (n, role) for n, role in active}
    sp = get_spreadsheet()
    for tab in CS_DS_MASTER_TABS:
        ws = sp.worksheet(tab)
        header = ws.get("A1:I1")
        if not header or _pad9(header[0])[:9] != CS_DS_MASTER_HEADER:
            # Fix header only — do not touch data rows.
            ws.update(
                values=[CS_DS_MASTER_HEADER],
                range_name="A1:I1",
                value_input_option="RAW",
            )
            time.sleep(0.5)

        live = ws.get("A2:I300") or []
        live_keys: set[str] = set()
        last_data_row = 1
        bad = {"#N/A", "#REF!", "#VALUE!", "#ERROR!"}
        for i, row in enumerate(live):
            name = (row[0] if row else "").strip()
            if not name or name in bad:
                continue
            live_keys.add(name_key(name))
            last_data_row = i + 2

        appends: list[list[str]] = []
        for name, role in active:
            if name_key(name) in live_keys:
                continue
            appends.append([name, role, "", "", "", "", "", "", ""])
            live_keys.add(name_key(name))

        if appends:
            start = last_data_row + 1
            end = start + len(appends) - 1
            ws.update(
                values=appends,
                range_name=f"A{start}:I{end}",
                value_input_option="RAW",
            )
            time.sleep(1)
            log(f"{tab}: appended {len(appends)} new Active: "
                f"{[r[0] for r in appends]}")
            last_data_row = end
        else:
            log(f"{tab}: roster OK — all {len(active)} Active present "
                f"(D–I untouched)")

        end_row = max(last_data_row, 1 + len(active))
        _apply_cs_ds_validations(ws, tab, last_row=end_row)
        _apply_cs_ds_conditional_formats(ws, tab, last_row=end_row)
        # Drop leftover FILTER formulas in A2/B2 if someone reintroduced them:
        # only when A2 looks like a formula AND A3 is empty of static spill conflict.
        a2b2 = ws.get("A2:B2", value_render_option="FORMULA") or [[]]
        a2 = str(a2b2[0][0]) if a2b2 and a2b2[0] else ""
        if a2.startswith("=") and "FILTER" in a2.upper():
            log(
                f"{tab}: WARNING FILTER still in A2 — "
                f"run restore_cs_ds_masters_from_archive() to flatten"
            )


def _ensure_cs_ds_master_formulas() -> None:
    """Compatibility wrapper: roster sync only (no FILTER, no pref writes)."""
    _ensure_cs_ds_master_roster()


def _ensure_cs_ds_master_validations() -> None:
    """Re-apply D–H dropdowns + value colors on member rows without clearing values."""
    sp = get_spreadsheet()
    for tab in CS_DS_MASTER_TABS:
        ws = sp.worksheet(tab)
        names = _cs_ds_live_names(ws)
        last_row = 1 + len(names)
        _apply_cs_ds_validations(ws, tab, last_row=last_row)
        _apply_cs_ds_conditional_formats(ws, tab, last_row=last_row)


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


def _verify_roster_completeness() -> int:
    """OCR names vs Base Active; fails only on missing names (no fixed Active size)."""
    script = Path(__file__).resolve().parent / "scripts" / "verify_roster_completeness.py"
    if not script.is_file():
        log(f"Roster-Check fehlt: {script}")
        return 1
    log("Roster-Completeness (OCR vs DawN - Base Active) …")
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
    if result.returncode != 0:
        log("Roster-Completeness FAIL — fehlende Namen vor Claim 'fertig' beheben")
    return result.returncode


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
        deploy_rc = _export_and_deploy_dashboard()
        roster_rc = _verify_roster_completeness()
        if deploy_rc != 0:
            log(f"Maintain FEHLER: Dashboard-Deploy exit {deploy_rc} (kein ✓)")
            return 1
        if roster_rc != 0:
            log("Maintain mit Roster-Warnung beendet")
            return roster_rc
        log("Maintain abgeschlossen ✓")
        return 0
    except Exception as exc:
        log(f"Maintain Fehler: {exc}")
        log(traceback.format_exc())
        return 1


def _export_and_deploy_dashboard() -> int:
    """Sheet → dashboard.json → Cloudflare Pages (/dashboard/). Exit-Code des Deploys."""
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
        for line in result.stdout.strip().splitlines()[-15:]:
            log(line)
    if result.returncode != 0:
        err = (result.stderr or result.stdout or "").strip()[-500:]
        log(f"Dashboard-Deploy Fehler (exit {result.returncode}): {err}")
        return result.returncode
    log("Dashboard Deploy ✓")
    return 0


if __name__ == "__main__":
    sys.exit(main())
