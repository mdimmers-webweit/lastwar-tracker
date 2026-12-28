#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""src/analyze/kills.py — Kills Sheet aufbauen."""

import time
from datetime import date
from src.analyze.base import (
    BATCH_SIZE, get_or_create_worksheet,
    ask_claude, parse_json, list_result_files, load_result,
    pending_manifests, save_result, save_manifest,
    name_key, load_name_corrections, resolve_ocr_name, read_members_base, MEMBER_NAME_REF,
    match_ocr_to_member,
    format_header, set_column_widths, apply_number_format, col_letter, log,
)
from src.analyze.local_ocr import ocr_screens

KILLS_TAB   = "Kills"


def _name_key(name: str) -> str:
    return name_key(name)


def _week_label(datum: str) -> str:
    """ISO-Kalenderwoche eines Datums (YYYY-MM-DD) → 'YYYY-KWnn'.
    Sortiert als String chronologisch (auch über Jahreswechsel)."""
    iso = date.fromisoformat(datum).isocalendar()
    return f"{iso.year}-KW{iso.week:02d}"


# ============================================================
# OCR – KILLS
# ============================================================
def analyze_kills_manifest(manifest: dict) -> dict:
    screens   = manifest.get("screens", [])
    collected = ocr_screens(
        screens, kind="kills", value_field="kills",
        vision_fn=_vision_kills, want_alliance_rank=True,
    )
    return {
        "workflow":  "staerke_kills",
        "datum":     manifest.get("date", ""),
        "eintraege": collected,
    }


def _vision_kills(screens: list[str]) -> list[dict]:
    grouped   = [screens[i:i + BATCH_SIZE] for i in range(0, len(screens), BATCH_SIZE)]
    collected = []

    for group in grouped:
        prompt = f"""You will receive {len(group)} screenshots from the Last War alliance kills ranking.

Extract ALL visible player rows from the main list.

Each row contains:
- "rang": rank number as string
- "name": exact player name as shown
- "kills": kill count as digits only
- "alliance_rank": alliance rank badge (R1, R2, R3, R4, or R5), use "" if not visible

Rules:
- Extract every visible row
- Do NOT include the detached self-rank box at the bottom
- Keep player names exactly as shown

Return ONLY valid JSON:
{{
  "screens": [
    {{
      "eintraege": [
        {{"rang":"1","name":"PlayerName","kills":"12345678","alliance_rank":"R4"}}
      ]
    }}
  ]
}}"""

        raw  = ask_claude(group, prompt)
        data = parse_json(raw)

        for screen in data.get("screens", []):
            for e in screen.get("eintraege", []):
                rang = str(e.get("rang", "")).strip()
                name = str(e.get("name", "")).strip()
                kills = str(e.get("kills", "")).strip()
                ar    = str(e.get("alliance_rank", "")).strip().upper()

                if not rang.isdigit() or not name:
                    continue
                kills_clean = "".join(c for c in kills if c.isdigit())
                if not kills_clean:
                    continue

                entry = {"rang": str(int(rang)), "name": name, "kills": kills_clean}
                if ar in {"R1", "R2", "R3", "R4", "R5"}:
                    entry["alliance_rank"] = ar
                collected.append(entry)

    return collected


def run_pending_ocr() -> None:
    items = pending_manifests("staerke_kills")
    if not items:
        log("Keine neuen Kills-Manifeste")
        return
    log(f"{len(items)} Kills-Manifest(e) werden analysiert...")
    for path, manifest in items:
        try:
            result      = analyze_kills_manifest(manifest)
            result_file = save_result(path, result)
            manifest["ocr_done"]         = True
            manifest["ocr_done_at"]      = __import__("datetime").datetime.now().isoformat()
            manifest["result_json_path"] = result_file
            save_manifest(path, manifest)
            log(f"Kills OCR abgeschlossen: {len(result['eintraege'])} Einträge")
        except Exception as e:
            log(f"Fehler bei {path}: {e}")


def drop_cut_readings(values: list[int]) -> list[int]:
    """Drop readings that are another reading of the same day minus its last digit(s)."""
    texts = {str(v) for v in values}
    return [v for v in values
            if not any(t != str(v) and t.startswith(str(v)) for t in texts)]


def pick_monotonic(per_day: dict[str, list[int]]) -> dict[str, int]:
    """One kill value per day from possibly conflicting OCR readings.

    Kills are cumulative, so a day's value can never exceed a later day's.
    Taking the daily maximum let misreads win (a digit read 6→8, or another
    player's row read as this name) and produced negative weekly gains.
    Walk backwards: the latest day takes its lowest reading, every earlier
    day the highest reading not above the following day's value.
    """
    chosen: dict[str, int] = {}
    ceiling = None
    for day in sorted(per_day, reverse=True):
        vals = sorted(drop_cut_readings(per_day[day]))
        if ceiling is None:
            pick = vals[0]
        else:
            fitting = [v for v in vals if v <= ceiling]
            pick = fitting[-1] if fitting else vals[0]
        chosen[day] = pick
        ceiling = pick if ceiling is None else min(ceiling, pick)
    return chosen


# ============================================================
# KILLS SHEET
# ============================================================
def rebuild_kills_sheet() -> None:
    run_pending_ocr()

    corrections                  = load_name_corrections()
    member_names, member_row, _r = read_members_base()
    member_keys                  = {_name_key(n): n for n in member_names}

    # 1) Rohdaten pro exaktem Datum sammeln: alle Lesungen je Spieler/Tag,
    #    danach monoton auswählen (Kills sind kumulativ, siehe pick_monotonic).
    candidates: dict[str, dict[str, list[int]]] = {}
    for path in list_result_files("staerke_kills"):
        data  = load_result(path)
        datum = data.get("datum", "")
        if not datum:
            continue
        for e in data.get("eintraege", []):
            name  = resolve_ocr_name(str(e.get("name", "")), corrections)
            kills = str(e.get("kills", ""))
            key   = _name_key(name)
            if not key:
                continue
            val = int("".join(c for c in kills if c.isdigit()) or 0)
            candidates.setdefault(key, {}).setdefault(datum, []).append(val)

    raw_by_date: dict[str, dict[str, int]] = {}
    for key, per_day in candidates.items():
        for datum, val in pick_monotonic(per_day).items():
            raw_by_date.setdefault(datum, {})[key] = val

    # 2) Auf Kalenderwochen aggregieren: pro KW zählt die jüngste Lesung der
    #    Woche (i. d. R. der Sonntags-Lauf). Spätere Tage überschreiben frühere.
    by_date: dict[str, dict[str, int]] = {}
    for datum in sorted(raw_by_date):
        try:
            wk = _week_label(datum)
        except ValueError:
            log(f"Kills: ungültiges Datum übersprungen: {datum!r}")
            continue
        bucket = by_date.setdefault(wk, {})
        for key, val in raw_by_date[datum].items():
            bucket[key] = val

    dates    = sorted(by_date.keys())
    all_keys = set(k for d in dates for k in by_date[d])

    # Kills-Key → Member-Key Mapping: exakt → Similarity 0.75 (fängt OCR-Varianten
    # wie luzrizzo/luzrrizzo) → CJK-Containment (z. B. 優奈Yuna -> "yuna").
    kills_to_member: dict[str, str] = {}
    for kkey in all_keys:
        m = match_ocr_to_member(kkey, member_keys)
        if m:
            kills_to_member[kkey] = m

    # Alle OCR-Varianten pro Member zusammenführen
    member_data: dict[str, dict[str, int]] = {}
    for kkey in all_keys:
        mk = kills_to_member.get(kkey)
        if not mk:
            continue
        if mk not in member_data:
            member_data[mk] = {}
        for datum, val in [(d, by_date[d].get(kkey, 0)) for d in dates]:
            if val > member_data[mk].get(datum, 0):
                member_data[mk][datum] = val

    rows_data = []
    seen = set()
    for mk in sorted(member_data, key=lambda m: -(sum(member_data[m].values()))):
        if mk in seen:
            continue
        seen.add(mk)
        rows_data.append((mk, [member_data[mk].get(d, 0) for d in dates]))

    rows_data.sort(key=lambda x: next((v for v in reversed(x[1]) if v), 0), reverse=True)

    headers  = ["Name"] + dates
    all_rows = [headers]
    for key, vals in rows_data:
        row_idx   = member_row.get(key)
        name_cell = f"={MEMBER_NAME_REF}{row_idx}" if row_idx else member_keys.get(key, key)
        all_rows.append([name_cell] + [v if v > 0 else "" for v in vals])

    ws = get_or_create_worksheet(KILLS_TAB, rows=len(rows_data) + 10, cols=len(headers) + 2)
    ws.clear()
    ws.update(
        values=all_rows,
        range_name=f"A1:{col_letter(len(headers))}{len(all_rows)}",
        value_input_option="USER_ENTERED"
    )
    time.sleep(1)
    format_header(ws, len(headers))
    set_column_widths(ws, [200] + [110] * len(dates))
    apply_number_format(ws, start_col=1, end_col=len(headers), n_rows=len(all_rows))
    log(f"Kills Sheet aufgebaut: {len(rows_data)} Spieler, {len(dates)} KW-Spalten")
