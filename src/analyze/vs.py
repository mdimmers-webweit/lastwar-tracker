#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""
src/analyze/vs.py — VS Sheet aufbauen.

Drei Bereiche auf einem Blatt:
  1. Wochensummen-Historie: Name | KW1 | KW2 | ...
  2. Aktuelle Woche Tagesergebnisse: Name | Mo | Di | Mi | Do | Fr | Sa
  3. Unter-Schwellenwert-Statistik: Name | Anzahl < 7.2M | Tage
"""

import glob
import json
import os
import time
from datetime import datetime, date

from src.analyze.base import (
    BATCH_SIZE, get_or_create_worksheet, get_spreadsheet,
    ask_claude, parse_json, list_result_files, load_result,
    pending_manifests, save_result, save_manifest,
    name_key, load_name_corrections, resolve_ocr_name, read_members_base, read_active_member_keys,
    MEMBER_NAME_REF,     match_ocr_to_member,
    format_header, set_column_widths, apply_number_format, cell_int, col_letter, log,
)
from src.analyze.activity import (
    VS_DAILY_MIN,
    VS_SAVE_MIN,
    _vs_min_for_day,
    fetch_dawn_daily_config,
    load_vs_week,
    vs_weeks_index,
)
from src.analyze.local_ocr import ocr_screens
from src.analyze.vs_compare import rebuild_vs_compare_sheet
from src.capture.base import CAPTURE_DIR, parse_berlin_time, vs_capture_valid

VS_TAB      = "VS"

# Aktive Mitglieder, die an einem Tag fehlen dürfen (Allianz verlassen o. Ä.).
# Mehr fehlende → unvollständiger Capture (Scroll zu früh gestoppt).
VS_COVERAGE_MAX_MISSING = 2


def _name_key(name: str) -> str:
    return name_key(name)


# ============================================================
# OCR – VS
# ============================================================
def analyze_vs_manifest(manifest: dict) -> dict:
    screens   = manifest.get("screens", [])
    collected = ocr_screens(
        screens, kind="vs", value_field="punkte",
        vision_fn=_vision_vs,
    )
    return {
        "workflow":  "vs_rang",
        "datum":     manifest.get("date", ""),
        "weekday":   manifest.get("file_label", ""),
        "eintraege": collected,
    }


def _vision_vs(screens: list[str]) -> list[dict]:
    grouped   = [screens[i:i + BATCH_SIZE] for i in range(0, len(screens), BATCH_SIZE)]
    collected = []

    for group in grouped:
        prompt = f"""You will receive {len(group)} screenshots from the Last War VS ranking.

Extract ALL visible player rows from the main list.

Each row contains:
- "rang": rank number as string
- "name": exact player name as shown
- "punkte": score as digits only

Rules:
- Extract every visible row
- Do NOT include the detached self-rank box at the bottom
- Keep player names exactly as shown

Return ONLY valid JSON:
{{
  "screens": [
    {{
      "eintraege": [
        {{"rang":"1","name":"PlayerName","punkte":"12000000"}}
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
                punkte = str(e.get("punkte", "")).strip()

                if not rang.isdigit() or not name:
                    continue
                punkte_clean = "".join(c for c in punkte if c.isdigit())
                if not punkte_clean:
                    continue

                collected.append({
                    "rang":   str(int(rang)),
                    "name":   name,
                    "punkte": punkte_clean,
                })

    return collected


def _validate_vs_day_coverage(datum: str, seen_member_keys: set[str],
                              member_keys: dict[str, str]) -> None:
    """Warnt wenn aktive Mitglieder im OCR eines Tages fehlen (Scroll/Match).

    Bewertet OCR-Präsenz (auch bei 0 Punkten). Früher: nur ``punkte > 0`` →
    Tage ohne Aktivität oder korrekt gelesene 0 wirkten wie Capture-Fehler.
    """
    active = read_active_member_keys()
    missing = [member_keys[k] for k in active
               if k in member_keys and k not in seen_member_keys]
    if len(missing) > VS_COVERAGE_MAX_MISSING:
        log(f"WARNUNG VS {datum}: Capture unvollständig – {len(missing)} aktive "
            f"Mitglieder fehlen in OCR (erlaubt max. {VS_COVERAGE_MAX_MISSING}): "
            + ", ".join(sorted(missing)))


def run_pending_ocr() -> None:
    for workflow, label in (("vs_rang", "VS"), ("vs_opp", "VS Opponent")):
        items = pending_manifests(workflow)
        if not items:
            log(f"Keine neuen {label}-Manifeste")
            continue
        log(f"{len(items)} {label}-Manifest(e) werden analysiert...")
        for path, manifest in items:
            try:
                result = analyze_vs_manifest(manifest)
                result["workflow"] = workflow
                result_file = save_result(path, result)
                manifest["ocr_done"] = True
                manifest["ocr_done_at"] = datetime.now().isoformat()
                manifest["result_json_path"] = result_file
                save_manifest(path, manifest)
                log(f"{label} OCR abgeschlossen: {len(result['eintraege'])} Einträge")
            except Exception as e:
                log(f"Fehler bei {path}: {e}")


# ============================================================
# VS SHEET AUFBAUEN  (identisches Layout wie Donations)
# ============================================================
def _vs_manifest_index(prefix: str = "vs_rang") -> dict[str, dict]:
    """Normpath result_json_path -> Manifest."""
    index: dict[str, dict] = {}
    for path in glob.glob(os.path.join(CAPTURE_DIR, "**", f"{prefix}_*.json"), recursive=True):
        try:
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
        except (OSError, json.JSONDecodeError):
            continue
        rjp = data.get("result_json_path", "")
        if rjp:
            index[os.path.normpath(rjp)] = data
    return index


def _vs_result_valid_for_sheet(result_path: str, manifest_index: dict[str, dict]) -> bool:
    """True wenn Result aus gültigem VS-Capture stammt (Nacht oder Catch-up)."""
    norm = os.path.normpath(result_path)
    manifest = manifest_index.get(norm)
    if manifest is None:
        return True
    captured_at = parse_berlin_time(manifest.get("captured_at", ""))
    if captured_at is None:
        return True
    return vs_capture_valid(captured_at, manifest.get("date", ""))


def _merge_vs_result(
    bucket: dict[str, dict[str, int]],
    seen: dict[str, set[str]],
    path: str,
    corrections: dict,
) -> None:
    """Merge OCR-Ergebnis.

    ``bucket``: nur Punkte > 0 (für Sheet-Werte).
    ``seen``: alle OCR-Namen-Keys des Tages inkl. 0 Punkte – für Coverage
    (sonst gelten inaktive Tage fälschlich als „Capture unvollständig“).
    """
    data = load_result(path)
    datum = data.get("datum", "")
    if not datum:
        return
    bucket.setdefault(datum, {})
    seen.setdefault(datum, set())
    for e in data.get("eintraege", []):
        _raw   = str(e.get("name", "")).strip()
        name   = resolve_ocr_name(_raw, corrections)
        punkte = str(e.get("punkte", ""))
        key    = _name_key(name)
        if not key:
            continue
        seen[datum].add(key)
        val = int("".join(c for c in punkte if c.isdigit()) or 0)
        if val and (key not in bucket[datum] or val > bucket[datum][key]):
            bucket[datum][key] = val


def rebuild_vs_sheet() -> None:
    run_pending_ocr()

    corrections                  = load_name_corrections()
    member_names, member_row, _r = read_members_base()
    member_keys                  = {_name_key(n): n for n in member_names}
    manifest_index               = _vs_manifest_index()

    by_date_valid: dict[str, dict[str, int]] = {}
    by_date_fallback: dict[str, dict[str, int]] = {}
    seen_valid: dict[str, set[str]] = {}
    seen_fallback: dict[str, set[str]] = {}
    for path in list_result_files("vs_rang"):
        if _vs_result_valid_for_sheet(path, manifest_index):
            _merge_vs_result(by_date_valid, seen_valid, path, corrections)
        else:
            _merge_vs_result(by_date_fallback, seen_fallback, path, corrections)

    by_date: dict[str, dict[str, int]] = {}
    seen_ocr: dict[str, set[str]] = {}
    for datum in sorted(set(by_date_valid) | set(by_date_fallback)):
        if by_date_valid.get(datum):
            by_date[datum] = by_date_valid[datum]
            seen_ocr[datum] = seen_valid.get(datum, set())
        else:
            log(f"WARNUNG VS {datum}: nur Tages-Capture (Cron verpasst?) – Fallback")
            by_date[datum] = by_date_fallback.get(datum, {})
            seen_ocr[datum] = seen_fallback.get(datum, set())

    dates    = sorted(by_date.keys())
    all_keys = set(k for d in dates for k in by_date[d])
    all_keys |= set(k for d in dates for k in seen_ocr.get(d, ()))

    # OCR-Key → Member-Key (exakt, sonst Similarity 0.75, sonst CJK-Containment).
    # Letzteres fängt Mitglieder mit chinesischen/japanischen Zeichen, deren
    # name_key auf den lateinischen Rest schrumpft (優奈Yuna -> "yuna"), während
    # die OCR daraus "278yuna"/"7ryuna" macht (Similarity unter 0.75).
    vs_to_member: dict[str, str] = {}
    for skey in all_keys:
        m = match_ocr_to_member(skey, member_keys)
        if m:
            vs_to_member[skey] = m

    # Mehrere OCR-Schreibweisen desselben Members zusammenführen (Max pro Tag).
    # Sonst "gewinnt" eine Schreibweise (höchste Summe) und überschreibt die Tage
    # der anderen mit 0 – z.B. "Königinnenreich" (korrekt, viele Tage) verdrängt
    # "Kéniginnenreich" (Montag verlesen) → Montag fälschlich 0.
    member_vals: dict[str, list[int]] = {}
    for skey in all_keys:
        mk = vs_to_member.get(skey)
        if not mk:
            continue
        vals = member_vals.setdefault(mk, [0] * len(dates))
        for i, d in enumerate(dates):
            v = by_date[d].get(skey, 0)
            if v > vals[i]:
                vals[i] = v

    # Alle aktiven Roster-Mitglieder anzeigen (auch ohne OCR-Treffer → 0).
    for mk in read_active_member_keys():
        member_vals.setdefault(mk, [0] * len(dates))

    # Vollständigkeit nur für die aktuelle ISO-Woche prüfen (ältere Captures
    # hatten andere Roster-Größen → sonst tausende Fehlalarme).
    # Präsenz = im OCR gesehen (auch 0 Punkte), nicht nur Punkte > 0.
    if dates:
        try:
            cur_week = date.fromisoformat(dates[-1]).isocalendar()[:2]
            check_dates = [d for d in dates
                           if date.fromisoformat(d).isocalendar()[:2] == cur_week]
        except ValueError:
            check_dates = [dates[-1]]
        for d in check_dates:
            day_seen = {
                vs_to_member[sk]
                for sk in seen_ocr.get(d, ())
                if sk in vs_to_member
            }
            _validate_vs_day_coverage(d, day_seen, member_keys)

    rows_data = list(member_vals.items())
    rows_data.sort(key=lambda x: next((v for v in reversed(x[1]) if v), 0), reverse=True)

    # Aktuelle Woche (ISO Mo–So). Tagesgrenze 3 Uhr steckt schon im datum.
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

    ws = get_or_create_worksheet(VS_TAB, rows=len(rows_data) + 10, cols=len(headers) + 2)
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

    # Kopfzeile + Namensspalte fixieren
    _freeze_panes(ws, rows=1, cols=1)

    # Nur die aktuelle Woche zeigen: Tagesspalten außerhalb der laufenden Woche
    # ausblenden. Name/Latest/Weekly Avg + aktuelle Tage bleiben sichtbar.
    cur_week_dates = {dates[i] for i in week_idx}
    hide_cols = [3 + j for j, d in enumerate(dates_desc) if d not in cur_week_dates]
    _set_columns_hidden(ws, total_cols=len(headers), hide_cols=hide_cols)

    # Dynamische Threshold-Färbung: Save + Push-Basis 7.2M (Push optional höher)
    try:
        dawn_cfg = fetch_dawn_daily_config()
        weeks = vs_weeks_index(dawn_cfg)
    except Exception as exc:
        log(f"VS threshold: config fetch failed ({exc}), using 7.2M for all")
        weeks = {}

    legend_cfg = {
        "vs_min_daily": VS_DAILY_MIN,
        "vs_min_save": VS_SAVE_MIN,
    }
    day_thresholds: dict[str, int] = {}
    for d_str in dates:
        day = date.fromisoformat(d_str)
        if day.weekday() == 6:
            day_thresholds[d_str] = 0
            continue
        iso = day.isocalendar()
        week_entry = weeks.get((iso.year, iso.week), {})
        week_mode = week_entry.get("mode", "push")
        day_thresholds[d_str] = _vs_min_for_day(day, week_mode, legend_cfg, week_entry)

    color_cols = [1, 2] + [3 + j for j, d in enumerate(dates_desc) if d in cur_week_dates]
    _apply_threshold_colors(ws, all_rows, color_cols, dates_desc, day_thresholds)

    log(f"VS Sheet aufgebaut: {len(rows_data)} Spieler, "
        f"{len(dates)} Tagesspalten ({len(cur_week_dates)} aktuelle Woche sichtbar)")
    rebuild_vs_compare_sheet()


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


def _apply_threshold_colors(
    ws,
    all_rows: list,
    color_cols: list[int],
    dates_desc: list[str],
    day_thresholds: dict[str, int],
) -> None:
    """Color cells red when VS points are below the dynamic per-day threshold.

    Latest (col 1) and Weekly Avg (col 2) use the lowest non-zero threshold
    of the current week as reference. Date columns use their own day threshold."""
    sp = get_spreadsheet()
    sheet_id = ws._properties["sheetId"]
    n_rows = len(all_rows)
    if n_rows < 2 or not color_cols:
        return
    max_col = max(len(r) for r in all_rows)

    col_to_date = {}
    for j, d in enumerate(dates_desc):
        col_to_date[3 + j] = d

    non_zero = [t for t in day_thresholds.values() if t > 0]
    summary_threshold = min(non_zero) if non_zero else VS_DAILY_MIN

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

    for row_idx, row in enumerate(all_rows[1:], start=1):
        for col_idx in color_cols:
            if col_idx >= len(row):
                continue
            val_str = row[col_idx]
            if str(val_str).startswith("="):
                continue
            val = cell_int(val_str)
            d_str = col_to_date.get(col_idx)
            if d_str:
                threshold = day_thresholds.get(d_str, VS_DAILY_MIN)
            else:
                threshold = summary_threshold
            if threshold <= 0:
                continue
            if val < threshold:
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
        log(f"VS-Färbung fehlgeschlagen: {e}")
