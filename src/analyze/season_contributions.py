#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""src/analyze/season_contributions.py — Saisonbeitrags-Tabs aufbauen."""

import re
import time
from datetime import datetime

from src.analyze.base import (
    BATCH_SIZE,
    MEMBER_NAME_REF,
    apply_number_format,
    ask_claude,
    col_letter,
    format_header,
    get_or_create_worksheet,
    get_spreadsheet,
    load_name_corrections,
    load_result,
    log,
    match_ocr_to_member,
    name_key,
    parse_json,
    pending_manifests,
    read_members_base,
    save_manifest,
    save_result,
    set_column_widths,
    list_result_files,
    resolve_ocr_name,
)
from src.analyze.local_ocr import ocr_screens

# Season 5 has three categories. Kristallgold was captured as "season_support"
# until 2026-12-13 (all of that data is Season 5), so it is read as legacy input.
SEASON_CATEGORIES = [
    {
        "key": "crystal",
        "workflow": "season_crystal",
        "legacy_workflows": ("season_support",),
        "tab": "Season - Crystal Gold",
        "label": "Crystal Gold",
        "weight": 0.40,
    },
    {
        "key": "conquest",
        "workflow": "season_conquest",
        "tab": "Season - Conquest",
        "label": "Conquest",
        "weight": 0.30,
    },
    {
        "key": "defeat",
        "workflow": "season_defeat",
        "tab": "Season - Defeat",
        "label": "Kills",
        "weight": 0.30,
    },
]

SEASON_TAB_RENAMES = {
    "Saison - Unterstützung": "Season - Mutual Assistance",
    "Saison - Aufräumen": "Season - Clean Up",
    "Saison - Eroberung": "Season - Conquest",
    "Saison - Eliminierung": "Season - Defeat",
    # Season 5: this tab always held Kristallgold (rename keeps formulas pointing at it).
    "Season - Mutual Assistance": "Season - Crystal Gold",
}


def rename_legacy_season_tabs() -> None:
    """Rename German season tabs in place so existing data and formulas stay intact."""
    spreadsheet = get_spreadsheet()
    titles = {ws.title for ws in spreadsheet.worksheets()}
    for old, new in SEASON_TAB_RENAMES.items():
        if old not in titles:
            continue
        if new in titles:
            log(f"Season tab '{new}' already exists – leaving '{old}' unchanged")
            continue
        spreadsheet.worksheet(old).update_title(new)
        titles.discard(old)
        titles.add(new)
        time.sleep(1)
        log(f"Renamed tab '{old}' → '{new}'")


def _name_key(name: str) -> str:
    return name_key(name)


# Rank medals (1-3) and the thin "4" are read as junk in front of the tag,
# e.g. "Be [DawN] mandarin", "8) [DawN] Heelraiser", "Kal [DawN]1 damboddan".
# Everything up to and including the alliance tag is dropped.
_TAG_WITH_PREFIX = re.compile(r"^.{0,8}?\[[^\]]{1,10}\]\d?\s*")


def _strip_alliance_tag(name: str) -> str:
    return _TAG_WITH_PREFIX.sub("", name, count=1).strip()


# The Season list cuts long names ("DesertSnip", "AJ die Best"). A cut name is
# matched to a member only when it is long enough and unambiguous.
TRUNCATED_MIN_KEY = 8


def _match_season_member(ranking_key: str, member_keys: dict[str, str]) -> str | None:
    member_key = match_ocr_to_member(ranking_key, member_keys)
    if member_key or len(ranking_key) < TRUNCATED_MIN_KEY:
        return member_key
    candidates = [mk for mk in member_keys if mk.startswith(ranking_key)]
    return candidates[0] if len(candidates) == 1 else None


def _vision_season(screens: list[str], label: str) -> list[dict]:
    grouped = [screens[i:i + BATCH_SIZE] for i in range(0, len(screens), BATCH_SIZE)]
    collected = []

    for group in grouped:
        prompt = f"""You will receive {len(group)} screenshots from the Last War "{label}" alliance contribution ranking.

Extract ALL visible player rows from the main list.

Each row contains:
- "rang": ranking number as string
- "name": exact player name as shown
- "punkte": contribution points as digits only

Rules:
- Extract every visible row
- Do NOT include the detached self-rank box at the bottom
- Strip alliance tags such as [DawN] from names; keep only the player name

Return ONLY valid JSON:
{{
  "screens": [
    {{
      "eintraege": [
        {{"rang":"1","name":"PlayerName","punkte":"123456"}}
      ]
    }}
  ]
}}"""

        raw = ask_claude(group, prompt)
        data = parse_json(raw)
        for screen in data.get("screens", []):
            for entry in screen.get("eintraege", []):
                rang = str(entry.get("rang", "")).strip()
                name = str(entry.get("name", "")).strip()
                punkte = str(entry.get("punkte", "")).strip()
                name = _strip_alliance_tag(name)
                if not rang.isdigit() or not name:
                    continue
                digits = "".join(c for c in punkte if c.isdigit())
                if not digits:
                    continue
                collected.append({
                    "rang": str(int(rang)),
                    "name": name,
                    "punkte": digits,
                })

    return collected


def analyze_season_manifest(manifest: dict, label: str) -> dict:
    screens = manifest.get("screens", [])
    collected = ocr_screens(
        screens,
        kind="season",
        value_field="punkte",
        vision_fn=lambda batch: _vision_season(batch, label),
    )
    return {
        "workflow": manifest.get("workflow", ""),
        "datum": manifest.get("date", ""),
        "eintraege": collected,
    }


def run_pending_ocr() -> None:
    for category in SEASON_CATEGORIES:
        workflows = (category["workflow"], *category.get("legacy_workflows", ()))
        items = [item for wf in workflows for item in pending_manifests(wf)]
        if not items:
            log(f"Keine neuen Saison-Manifeste für {category['tab']}")
            continue
        log(f"{len(items)} Saison-Manifest(e) für {category['tab']} werden analysiert...")
        for path, manifest in items:
            try:
                result = analyze_season_manifest(manifest, category["label"])
                result_file = save_result(path, result)
                manifest["ocr_done"] = True
                manifest["ocr_done_at"] = datetime.now().isoformat()
                manifest["result_json_path"] = result_file
                save_manifest(path, manifest)
                log(f"{category['tab']} OCR abgeschlossen: {len(result['eintraege'])} Einträge")
            except Exception as exc:
                log(f"Fehler bei {path}: {exc}")


def _build_tab(category: dict, corrections: dict, member_names: list[str], member_row: dict[str, int]) -> None:
    member_keys = {_name_key(name): name for name in member_names}
    by_date: dict[str, dict[str, int]] = {}

    workflows = (category["workflow"], *category.get("legacy_workflows", ()))
    for path in [p for wf in workflows for p in list_result_files(wf)]:
        data = load_result(path)
        datum = data.get("datum", "")
        if not datum:
            continue
        bucket = by_date.setdefault(datum, {})
        for entry in data.get("eintraege", []):
            name = resolve_ocr_name(
                _strip_alliance_tag(str(entry.get("name", "")).strip()),
                corrections,
            )
            punkte = str(entry.get("punkte", ""))
            key = _name_key(name)
            if not key:
                continue
            value = int("".join(c for c in punkte if c.isdigit()) or 0)
            if value > bucket.get(key, 0):
                bucket[key] = value

    dates = sorted(by_date.keys())
    all_keys = set(k for d in dates for k in by_date[d])

    ranking_to_member: dict[str, str] = {}
    for ranking_key in all_keys:
        member_key = _match_season_member(ranking_key, member_keys)
        if member_key:
            ranking_to_member[ranking_key] = member_key

    member_vals: dict[str, list[int]] = {}
    for ranking_key in all_keys:
        member_key = ranking_to_member.get(ranking_key)
        if not member_key:
            continue
        vals = member_vals.setdefault(member_key, [0] * len(dates))
        for idx, datum in enumerate(dates):
            vals[idx] = max(vals[idx], by_date[datum].get(ranking_key, 0))

    rows_data = list(member_vals.items())
    rows_data.sort(key=lambda item: item[1][-1] if item[1] else 0, reverse=True)

    dates_desc = list(reversed(dates))
    headers = ["Name", "Latest", "Daily Gain"] + dates_desc
    all_rows = [headers]
    for member_key, vals in rows_data:
        row_idx = member_row.get(member_key)
        name_cell = f"={MEMBER_NAME_REF}{row_idx}" if row_idx else member_keys.get(member_key, member_key)
        latest = vals[-1] if vals else 0
        prev = vals[-2] if len(vals) > 1 else 0
        gain = max(latest - prev, 0)
        all_rows.append([name_cell, latest, gain] + list(reversed(vals)))

    ws = get_or_create_worksheet(category["tab"], rows=len(all_rows) + 10, cols=len(headers) + 2)
    ws.clear()
    ws.update(
        values=all_rows,
        range_name=f"A1:{col_letter(len(headers))}{len(all_rows)}",
        value_input_option="USER_ENTERED",
    )
    time.sleep(1)
    format_header(ws, len(headers))
    set_column_widths(ws, [200, 110, 110] + [100] * len(dates_desc))
    apply_number_format(ws, start_col=1, end_col=len(headers), n_rows=len(all_rows))
    log(f"{category['tab']} aufgebaut: {len(rows_data)} Spieler, {len(dates)} Datumsspalten")


def rebuild_season_sheets() -> None:
    rename_legacy_season_tabs()
    run_pending_ocr()
    corrections = load_name_corrections()
    member_names, member_row, _roles = read_members_base()
    for category in SEASON_CATEGORIES:
        _build_tab(category, corrections, member_names, member_row)
