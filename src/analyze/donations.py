#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""src/analyze/donations.py — Spende Sheet aufbauen."""

import time
from datetime import date
from src.analyze.base import (
    BATCH_SIZE, get_or_create_worksheet, get_spreadsheet,
    ask_claude, parse_json, list_result_files, load_result,
    pending_manifests, save_result, save_manifest,
    name_key, load_name_corrections, resolve_ocr_name, read_members_base, MEMBER_NAME_REF,
    match_ocr_to_member,
    format_header, set_column_widths, apply_number_format, cell_int, col_letter, log,
)
from src.analyze.local_ocr import ocr_screens

SPENDE_TAB  = "Donations"

SPENDE_MIN_THRESHOLD = 5000  # Unter diesem Wert → rot


def _name_key(name: str) -> str:
    return name_key(name)


# ============================================================
# OCR – SPENDE
# ============================================================
def analyze_spende_manifest(manifest: dict) -> dict:
    screens   = manifest.get("screens", [])
    collected = ocr_screens(
        screens, kind="donations", value_field="spende",
        vision_fn=_vision_spende,
    )
    return {
        "workflow":  "staerke_spende",
        "datum":     manifest.get("date", ""),
        "eintraege": collected,
    }


def _vision_spende(screens: list[str]) -> list[dict]:
    grouped   = [screens[i:i + BATCH_SIZE] for i in range(0, len(screens), BATCH_SIZE)]
    collected = []

    for group in grouped:
        prompt = f"""You will receive {len(group)} screenshots from the Last War alliance donation ranking.

Extract ALL visible player rows from the main list.

Each row contains:
- "rang": rank number as string
- "name": exact player name as shown
- "spende": donation value as digits only

Rules:
- Extract every visible row
- Do NOT include the detached self-rank box at the bottom
- Keep player names exactly as shown

Return ONLY valid JSON:
{{
  "screens": [
    {{
      "eintraege": [
        {{"rang":"1","name":"PlayerName","spende":"12345"}}
      ]
    }}
  ]
}}"""

        raw  = ask_claude(group, prompt)
        data = parse_json(raw)

        for screen in data.get("screens", []):
            for e in screen.get("eintraege", []):
                rang   = str(e.get("rang", "")).strip()
                name   = str(e.get("name", "")).strip()
                spende = str(e.get("spende", "")).strip()

                if not rang.isdigit() or not name:
                    continue
                spende_clean = "".join(c for c in spende if c.isdigit())
                if not spende_clean:
                    continue

                collected.append({
                    "rang":   str(int(rang)),
                    "name":   name,
                    "spende": spende_clean,
                })

    return collected


def run_pending_ocr() -> None:
    items = pending_manifests("staerke_spende")
    if not items:
        log("Keine neuen Spende-Manifeste")
        return
    log(f"{len(items)} Spende-Manifest(e) werden analysiert...")
    for path, manifest in items:
        try:
            result      = analyze_spende_manifest(manifest)
            result_file = save_result(path, result)
            manifest["ocr_done"]         = True
            manifest["ocr_done_at"]      = __import__("datetime").datetime.now().isoformat()
            manifest["result_json_path"] = result_file
            save_manifest(path, manifest)
            log(f"Spende OCR abgeschlossen: {len(result['eintraege'])} Einträge")
        except Exception as e:
            log(f"Fehler bei {path}: {e}")


# ============================================================
# SPENDE SHEET
# ============================================================
def rebuild_spende_sheet() -> None:
    run_pending_ocr()

    corrections                  = load_name_corrections()
    member_names, member_row, _r = read_members_base()
    member_keys                  = {_name_key(n): n for n in member_names}

    by_date: dict[str, dict[str, int]] = {}
    for path in list_result_files("staerke_spende"):
        data  = load_result(path)
        datum = data.get("datum", "")
        if not datum:
            continue
        if datum not in by_date:
            by_date[datum] = {}
        for e in data.get("eintraege", []):
            _raw   = str(e.get("name", "")).strip()
            name   = resolve_ocr_name(_raw, corrections)
            spende = str(e.get("spende", ""))
            key    = _name_key(name)
            if not key:
                continue
            val = int("".join(c for c in spende if c.isdigit()) or 0)
            if key not in by_date[datum] or val > by_date[datum][key]:
                by_date[datum][key] = val

    dates    = sorted(by_date.keys())
    all_keys = set(k for d in dates for k in by_date[d])

    # Spende-Key → Member-Key Mapping: exakt → Similarity 0.75 → CJK-Containment
    # (z. B. 優奈Yuna -> "yuna", OCR "278yuna"/"7ryuna").
    spende_to_member: dict[str, str] = {}
    for skey in all_keys:
        m = match_ocr_to_member(skey, member_keys)
        if m:
            spende_to_member[skey] = m

    # Mehrere OCR-Schreibweisen desselben Members zusammenführen (Max pro Tag).
    # Sonst "gewinnt" eine Schreibweise (höchste Summe) und überschreibt die Tage
    # der anderen mit 0 – ein verlesener Name an einem Tag würde sonst den Wert
    # dieses Tages verlieren.
    member_vals: dict[str, list[int]] = {}
    for skey in all_keys:
        mk = spende_to_member.get(skey)
        if not mk:
            continue
        vals = member_vals.setdefault(mk, [0] * len(dates))
        for i, d in enumerate(dates):
            v = by_date[d].get(skey, 0)
            if v > vals[i]:
                vals[i] = v

    rows_data = list(member_vals.items())
    rows_data.sort(key=lambda x: next((v for v in reversed(x[1]) if v), 0), reverse=True)

    # Übersichts-Layout:
    #  A) neueste Tagesspalte zuerst (direkt neben den Namen)
    #  C) Status-Spalten: letzte Spende + Ø der AKTUELLEN Woche (Mo–So)
    # vals sind chronologisch (alt→neu); dates_desc/vals_desc = neu→alt.
    #
    # Die Spende setzt sich wöchentlich zurück (Mo–So, Tagesgrenze 3 Uhr steckt
    # bereits in game_date). Der Schnitt darf daher nur die laufende Woche
    # umfassen, sonst vermischt er Wochen. Woche = ISO-Woche der jüngsten Lesung.
    week_idx: list[int] = []
    if dates:
        try:
            cur_week = date.fromisoformat(dates[-1]).isocalendar()[:2]
            week_idx = [i for i, d in enumerate(dates)
                        if date.fromisoformat(d).isocalendar()[:2] == cur_week]
        except ValueError:
            week_idx = [len(dates) - 1]

    dates_desc = list(reversed(dates))
    headers  = ["Name", "Latest", "Weekly Avg"] + dates_desc
    all_rows = [headers]
    for mk, vals in rows_data:
        row_idx   = member_row.get(mk)
        name_cell = f"={MEMBER_NAME_REF}{row_idx}" if row_idx else member_keys.get(mk, mk)
        latest    = vals[-1] if vals else 0
        week_vals = [vals[i] for i in week_idx]
        avg_week  = round(sum(week_vals) / len(week_vals)) if week_vals else 0
        vals_desc = list(reversed(vals))
        all_rows.append([name_cell, latest, avg_week] + vals_desc)

    ws = get_or_create_worksheet(SPENDE_TAB, rows=len(rows_data) + 10, cols=len(headers) + 2)
    ws.clear()
    ws.update(
        values=all_rows,
        range_name=f"A1:{col_letter(len(headers))}{len(all_rows)}",
        value_input_option="USER_ENTERED"
    )
    time.sleep(1)
    format_header(ws, len(headers))
    set_column_widths(ws, [200, 90, 90] + [100] * len(dates_desc))
    apply_number_format(ws, start_col=1, end_col=len(headers), n_rows=len(all_rows))

    # B) Kopfzeile + Namensspalte fixieren
    _freeze_panes(ws, rows=1, cols=1)

    # Nur die aktuelle Woche zeigen: Datumsspalten außerhalb der laufenden
    # Woche (Mo–So) ausblenden. Name/Latest/Weekly Avg + Wochentage bleiben.
    cur_week_dates = {dates[i] for i in week_idx}
    hide_cols = [3 + j for j, d in enumerate(dates_desc) if d not in cur_week_dates]
    _set_columns_hidden(ws, total_cols=len(headers), hide_cols=hide_cols)

    # Rote Markierung für Werte unter Threshold – nur die SICHTBAREN Spalten
    # (Latest, Weekly Avg + aktuelle Tagesspalten). Hält den Batch klein und
    # zuverlässig; die ausgeblendete Historie braucht keine Färbung.
    color_cols = [1, 2] + [3 + j for j, d in enumerate(dates_desc) if d in cur_week_dates]
    _apply_threshold_colors(ws, all_rows, color_cols)

    log(f"Spende Sheet aufgebaut: {len(rows_data)} Spieler, "
        f"{len(dates)} Datumsspalten ({len(cur_week_dates)} aktuelle Woche sichtbar)")


def _set_columns_hidden(ws, total_cols: int, hide_cols: list[int]) -> None:
    """Blendet die Spalten in ``hide_cols`` (0-basiert) aus, alle anderen ein.

    Erst den gesamten Bereich einblenden (Reset eines evtl. alten Zustands),
    dann gezielt die gewünschten Spalten ausblenden."""
    sheet_id = ws._properties["sheetId"]
    reqs = [{
        "updateDimensionProperties": {
            "range": {"sheetId": sheet_id, "dimension": "COLUMNS",
                      "startIndex": 0, "endIndex": total_cols},
            "properties": {"hiddenByUser": False},
            "fields": "hiddenByUser",
        }
    }]
    for c in hide_cols:
        reqs.append({
            "updateDimensionProperties": {
                "range": {"sheetId": sheet_id, "dimension": "COLUMNS",
                          "startIndex": c, "endIndex": c + 1},
                "properties": {"hiddenByUser": True},
                "fields": "hiddenByUser",
            }
        })
    try:
        get_spreadsheet().batch_update({"requests": reqs})
    except Exception as e:
        log(f"Spalten ausblenden fehlgeschlagen: {e}")


def _freeze_panes(ws, rows: int, cols: int) -> None:
    """Fixiert die ersten ``rows`` Zeilen und ``cols`` Spalten (frozen panes)."""
    try:
        get_spreadsheet().batch_update({"requests": [{
            "updateSheetProperties": {
                "properties": {
                    "sheetId": ws._properties["sheetId"],
                    "gridProperties": {"frozenRowCount": rows, "frozenColumnCount": cols},
                },
                "fields": "gridProperties.frozenRowCount,gridProperties.frozenColumnCount",
            }
        }]})
    except Exception as e:
        log(f"Freeze fehlgeschlagen: {e}")


def _apply_threshold_colors(ws, all_rows: list, color_cols: list[int]) -> None:
    """Färbt die Zellen in ``color_cols`` (0-basiert) rot, wenn Spende
    < SPENDE_MIN_THRESHOLD (inkl. 0), sonst weiß.

    Setzt zuerst den gesamten Wertebereich auf weiß zurück (entfernt veraltete
    Farben aus früheren Läufen, da ``ws.clear()`` nur Werte, nicht Formate löscht)
    und färbt dann gezielt nur die übergebenen – sichtbaren – Spalten."""
    sp       = get_spreadsheet()
    sheet_id = ws._properties["sheetId"]
    n_rows   = len(all_rows)
    if n_rows < 2 or not color_cols:
        return
    max_col = max(len(r) for r in all_rows)

    requests = [{
        "repeatCell": {
            "range": {
                "sheetId": sheet_id,
                "startRowIndex": 1, "endRowIndex": n_rows,
                "startColumnIndex": 1, "endColumnIndex": max_col,
            },
            "cell": {"userEnteredFormat": {"backgroundColor": {"red": 1.0, "green": 1.0, "blue": 1.0}}},
            "fields": "userEnteredFormat.backgroundColor",
        }
    }]

    for row_idx, row in enumerate(all_rows[1:], start=1):   # 0-basierte Datenzeilen ab 1
        for col_idx in color_cols:
            if col_idx >= len(row):
                continue
            val_str = row[col_idx]
            if str(val_str).startswith("="):               # Formel-Zellen (Name) überspringen
                continue
            val = cell_int(val_str)
            if val < SPENDE_MIN_THRESHOLD:
                requests.append({
                    "repeatCell": {
                        "range": {
                            "sheetId": sheet_id,
                            "startRowIndex": row_idx, "endRowIndex": row_idx + 1,
                            "startColumnIndex": col_idx, "endColumnIndex": col_idx + 1,
                        },
                        "cell": {"userEnteredFormat": {"backgroundColor": {"red": 1.0, "green": 0.85, "blue": 0.85}}},
                        "fields": "userEnteredFormat.backgroundColor",
                    }
                })

    try:
        sp.batch_update({"requests": requests})
    except Exception as e:
        log(f"Spende-Färbung fehlgeschlagen: {e}")
