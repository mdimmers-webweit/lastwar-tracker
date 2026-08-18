#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""
src/analyze/ocr_tools.py — OCR Issues Sheet + Name Corrections Sheet.

OCR Issues Tab:
  Listet alle OCR-Namen die keinen direkten Member-Match haben,
  mit Similarity-Score und vorgeschlagenem Match.

Name Corrections Tab:
  Bidirektional: JSON → Sheet beim Rebuild.
  Sheet → JSON via sync_corrections_from_sheet().
"""

import json
import time
from difflib import SequenceMatcher

from src.analyze.base import (
    NAME_CORRECTIONS_FILE,
    get_or_create_worksheet, get_spreadsheet,
    list_result_files, load_result,
    name_key, load_name_corrections, resolve_ocr_name, read_members_base,
    match_ocr_to_member,
    format_header, set_column_widths, col_letter, log,
)

OCR_ISSUES_TAB   = "OCR Issues"
CORRECTIONS_TAB  = "Name Corrections"


def _safe_int(v) -> int:
    s = "".join(c for c in str(v) if c.isdigit())
    return int(s) if s else 0


def _sim(a: str, b: str) -> float:
    return SequenceMatcher(None, a, b).ratio()


def _load_member_keys() -> dict[str, str]:
    names, _row, _role = read_members_base()
    return {name_key(n): n for n in names}


# ============================================================
# OCR ISSUES SHEET
# ============================================================
def rebuild_ocr_issues_sheet() -> None:
    """
    Sammelt alle OCR-Namen aus allen Result-JSONs.
    Markiert:
      - MATCH     : exakter name_key Match mit Member
      - ALIAS     : über Corrections gemappt
      - SIM {n}%  : Similarity-Match >= 0.65
      - NO MATCH  : kein Match gefunden
    """
    corrections = load_name_corrections()
    member_keys = _load_member_keys()

    # Alle OCR-Namen sammeln: {ocr_name: {datum: count}}
    ocr_names: dict[str, dict[str, int]] = {}
    prefixes = [
        "staerke_kills",
        "staerke_spende",
        "vs_rang",
        "season_support",
        "season_cleanup",
        "season_conquest",
        "season_defeat",
    ]

    for prefix in prefixes:
        for path in list_result_files(prefix):
            data  = load_result(path)
            datum = data.get("datum", "")
            for e in data.get("eintraege", []):
                raw = str(e.get("name", "")).strip()
                if not raw:
                    continue
                if raw not in ocr_names:
                    ocr_names[raw] = {}
                ocr_names[raw][datum] = ocr_names[raw].get(datum, 0) + 1

    # Für jeden OCR-Namen Status bestimmen
    rows = []
    for raw_name, date_counts in sorted(ocr_names.items()):
        corrected = resolve_ocr_name(raw_name, corrections)
        k         = name_key(corrected)

        if k in member_keys:
            if corrected != raw_name:
                status = "ALIAS"
                matched = corrected
            else:
                status = "MATCH"
                matched = member_keys[k]
        else:
            # Similarity suchen
            best_s, best_mk = 0.0, None
            for mk, display in member_keys.items():
                s = _sim(k, mk)
                if s > best_s:
                    best_s, best_mk = s, mk

            if best_s >= 0.65:
                status  = f"SIM {best_s*100:.0f}%"
                matched = member_keys[best_mk]
            else:
                # CJK-Containment-Fallback: Mitglieder mit chinesischen/japanischen
                # Zeichen (優奈Yuna -> "yuna") liegen unter der Similarity-Schwelle,
                # werden aber über Präfix/Suffix sicher erkannt.
                cjk = match_ocr_to_member(k, member_keys)
                if cjk:
                    status  = "CJK"
                    matched = member_keys[cjk]
                else:
                    status  = "NO MATCH"
                    matched = ""

        last_seen  = max(date_counts.keys()) if date_counts else ""
        total_seen = sum(date_counts.values())

        rows.append([raw_name, status, matched, str(total_seen), last_seen])

    # Sortierung: NO MATCH zuerst, dann SIM, dann ALIAS, dann MATCH
    def sort_key(r):
        s = r[1]
        if s == "NO MATCH": return 0
        if s.startswith("SIM"): return 1
        if s == "ALIAS": return 2
        return 3

    rows.sort(key=sort_key)

    headers  = ["OCR Name", "Status", "Matched Member", "Count", "Last seen"]
    all_rows = [headers] + rows

    ws = get_or_create_worksheet(OCR_ISSUES_TAB, rows=len(rows) + 10, cols=6)
    ws.clear()
    ws.update(
        values=all_rows,
        range_name=f"A1:E{len(all_rows)}",
        value_input_option="USER_ENTERED"
    )
    time.sleep(1)
    format_header(ws, 5)
    set_column_widths(ws, [200, 90, 180, 60, 100])

    # Färbung: NO MATCH rot, SIM gelb, ALIAS blau, MATCH grün
    sp       = get_spreadsheet()
    sheet_id = ws._properties["sheetId"]
    requests = []
    color_map = {
        "NO MATCH": {"red": 1.0,  "green": 0.71, "blue": 0.71},
        "SIM":      {"red": 1.0,  "green": 0.95, "blue": 0.71},
        "ALIAS":    {"red": 0.71, "green": 0.85, "blue": 1.0},
        "MATCH":    {"red": 0.71, "green": 0.90, "blue": 0.71},
        "CJK":      {"red": 0.80, "green": 0.90, "blue": 0.80},
    }
    for i, row in enumerate(rows, start=2):
        status = row[1]
        key    = "SIM" if status.startswith("SIM") else status
        bg     = color_map.get(key, {"red": 1.0, "green": 1.0, "blue": 1.0})
        requests.append({"repeatCell": {
            "range": {"sheetId": sheet_id,
                      "startRowIndex": i - 1, "endRowIndex": i,
                      "startColumnIndex": 0, "endColumnIndex": 5},
            "cell": {"userEnteredFormat": {"backgroundColor": bg}},
            "fields": "userEnteredFormat.backgroundColor",
        }})

    if requests:
        try:
            sp.batch_update({"requests": requests})
        except Exception as e:
            log(f"OCR Issues Färbung fehlgeschlagen: {e}")

    no_match = sum(1 for r in rows if r[1] == "NO MATCH")
    sim      = sum(1 for r in rows if r[1].startswith("SIM"))
    log(f"OCR Issues Sheet: {len(rows)} Namen, {no_match} ohne Match, {sim} per Similarity")


# ============================================================
# NAME CORRECTIONS SHEET
# ============================================================
def rebuild_corrections_sheet() -> None:
    """Schreibt name_corrections.json ins Sheet."""
    corrections = load_name_corrections()

    headers  = ["OCR Name (wrong)", "Correct Name"]
    all_rows = [headers]
    for ocr, correct in sorted(corrections.items()):
        all_rows.append([ocr, correct])

    ws = get_or_create_worksheet(CORRECTIONS_TAB, rows=max(len(corrections) + 20, 200), cols=3)
    ws.clear()
    ws.update(
        values=all_rows,
        range_name=f"A1:B{len(all_rows)}",
        value_input_option="USER_ENTERED"
    )
    time.sleep(1)
    format_header(ws, 2)
    set_column_widths(ws, [220, 220])
    log(f"Name Corrections Sheet: {len(corrections)} Einträge")


def sync_corrections_from_sheet() -> int:
    """
    Liest Name Corrections aus dem Sheet und schreibt in JSON.
    Gibt Anzahl geänderter Einträge zurück.
    """
    ws     = get_or_create_worksheet(CORRECTIONS_TAB)
    values = ws.get_all_values()
    if not values or len(values) < 2:
        log("Name Corrections Sheet leer – nichts zu synchronisieren")
        return 0

    new_corrections: dict[str, str] = {}
    for row in values[1:]:
        if len(row) < 2:
            continue
        ocr     = row[0].strip()
        correct = row[1].strip()
        if ocr and correct and ocr != correct:
            new_corrections[ocr] = correct

    # Bestehende laden und mergen
    existing = load_name_corrections()
    changed  = 0
    for ocr, correct in new_corrections.items():
        if existing.get(ocr) != correct:
            existing[ocr] = correct
            changed += 1

    # Einträge die im Sheet gelöscht wurden auch aus JSON entfernen
    for ocr in list(existing.keys()):
        if ocr not in new_corrections:
            del existing[ocr]
            changed += 1

    with open(NAME_CORRECTIONS_FILE, "w", encoding="utf-8") as f:
        json.dump(existing, f, ensure_ascii=False, indent=2, sort_keys=True)

    log(f"Name Corrections synchronisiert: {changed} Änderungen, {len(existing)} Einträge gesamt")
    return changed
