#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""
src/analyze/vs_compare.py — DawN vs Gegner: nötig vs. unnötig.

Gegner kommen aus vs_opp-Captures (Ranking ohne „Your Alliance“-Filter).
Namen, die in DawN - Base stehen, zählen zu uns; alle anderen zur Gegnerallianz.

Pro Tag:
  Necessary  = min(DawN, Opponent + 1)   Punkte, die zum Sieg gebraucht wurden
  Unnecessary = max(0, DawN - Opponent)  Überhang nach dem Sieg
  Shortfall  = max(0, Opponent - DawN)   Fehlbetrag bei Niederlage

Pro Spieler wird der Allianz-Überhang den höchsten Scores oberhalb des
Tagesminimums zugeschlagen (Unnecessary). Unter dem Minimum: Needed more.

Opp-Cleaning (evidenzbasiert / tight, kein Top-N-Cap):
  1. Junk-OCR verwerfen
  2. Dawn-Punkte-Geister (exakter Unique-Score == DawN-Zeile)
  3. Same-Points-Ghosts nur bei Junk-Twin / Namens-Ähnlichkeit /
     alleinigem Nicht-Rundungs-Paar (OCR-Doppel der gleichen Zeile)
  4. Fuzzy-/Containment-Merge (höherer Score bleibt)
  5. Wenn unique > Allianz-Max → unclean (kein Win/Loss), nie still kappen
"""

from __future__ import annotations

import re
import time
from collections import Counter, defaultdict
from datetime import date
from difflib import SequenceMatcher

from src.analyze.activity import (
    VS_DAILY_MIN,
    VS_SAVE_MIN,
    fetch_dawn_daily_config,
    vs_weeks_index,
)
from src.analyze.base import (
    apply_number_format,
    col_letter,
    format_header,
    get_or_create_worksheet,
    get_spreadsheet,
    list_result_files,
    load_name_corrections,
    load_result,
    log,
    match_ocr_to_member,
    name_key,
    read_active_member_keys,
    read_members_base,
    resolve_ocr_name,
    set_column_widths,
)

VS_COMPARE_TAB = "VS Compare"
VS_OPP_TAB = "VS Opponent"

# Last War alliance roster hard cap. After cleanup, unique members above this
# flag the day unclean — never silently drop scores to invent Gap.
ALLIANCE_MAX_MEMBERS = 100
FUZZY_OPP_MERGE_RATIO = 0.85
FUZZY_OPP_CONTAINMENT_MIN = 6
SAME_POINTS_NAME_RATIO = 0.72


def _merge_prefix(prefix: str) -> dict[str, dict[str, int]]:
    corrections = load_name_corrections()
    bucket: dict[str, dict[str, int]] = {}
    for path in list_result_files(prefix):
        data = load_result(path)
        datum = data.get("datum", "")
        if not datum:
            continue
        day = bucket.setdefault(datum, {})
        for e in data.get("eintraege", []):
            raw = str(e.get("name", "")).strip()
            name = resolve_ocr_name(raw, corrections)
            key = name_key(name)
            if not key:
                continue
            val = int("".join(c for c in str(e.get("punkte", "")) if c.isdigit()) or 0)
            if val and val > day.get(key, 0):
                day[key] = val
                day[f"__name__{key}"] = name
    return bucket


def _split_dawn_opp(
    mixed: dict[str, int],
    member_keys: dict[str, str],
) -> tuple[dict[str, int], dict[str, tuple[str, int]]]:
    """mixed name_key→points plus __name__* display keys.

    Returns dawn member_key→points, opponent display_name→points.
    """
    scores = {k: v for k, v in mixed.items() if not str(k).startswith("__name__")}
    dawn: dict[str, int] = {}
    opp: dict[str, tuple[str, int]] = {}
    for key, val in scores.items():
        mk = match_ocr_to_member(key, member_keys)
        if mk:
            dawn[mk] = max(dawn.get(mk, 0), val)
            continue
        display = mixed.get(f"__name__{key}", key)
        prev = opp.get(key)
        if not prev or val > prev[1]:
            opp[key] = (display, val)
    return dawn, opp


def _is_junk_ocr_name(name: str, key: str) -> bool:
    """Clear OCR garbage (short/symbol). Digit-heavy gamertags are kept."""
    if not key or len(key) <= 2:
        return True
    letters = sum(1 for c in key if c.isalpha())
    digits = sum(1 for c in key if c.isdigit())
    if letters == 0:
        return True
    if letters == 1 and len(key) <= 3:
        return True
    if letters + digits < 3:
        return True
    if re.search(r"[=_]{2,}", name or ""):
        return True
    return False


def _is_round_score(val: int) -> bool:
    """Common floor/rounded scores — many real players can share these."""
    if val <= 0:
        return True
    for step in (1_000_000, 500_000, 250_000, 100_000, 50_000, 25_000):
        if val % step == 0:
            return True
    return False


def _display_quality(name: str, key: str) -> tuple:
    """Higher tuple wins when picking among OCR variants of one row."""
    junk = 1 if _is_junk_ocr_name(name, key) else 0
    max_run = max(
        (len(m.group(0)) for m in re.finditer(r"(.)\1+", (name or "").lower())),
        default=1,
    )
    letters = sum(1 for c in name if c.isalpha())
    digits = sum(1 for c in name if c.isdigit())
    weird = sum(1 for c in name if c in "=_)(]") + name.count("—")
    return (-junk, -weird, -max(0, max_run - 2), letters + digits, len(key))


def _clean_opponent_day(
    opp: dict[str, tuple[str, int]],
    dawn: dict[str, int],
    datum: str = "",
) -> tuple[dict[str, tuple[str, int]], list[str], bool]:
    """Dedupe OCR ghosts in an opponent day map.

    Evidence-based only (never top-N truncate):
      1. Junk OCR names (short/symbol)
      2. Exact points matching a unique DawN score (own-row misread)
      3. Same points + (junk twin / similar name / sole non-round pair)
      4. Fuzzy/containment name merge keeping higher score

    If unique count still exceeds alliance max → unclean (no Win/Loss).
    """
    cleaned = dict(opp)
    removed: list[str] = []
    label = datum or "?"

    for key, (display, val) in list(cleaned.items()):
        if not _is_junk_ocr_name(display, key):
            continue
        removed.append(f"junk_ocr {display!r} pts={val}")
        del cleaned[key]

    dawn_pts_count = Counter(dawn.values())
    dawn_pts = {v: k for k, v in dawn.items()}
    for key, (display, val) in list(cleaned.items()):
        if dawn_pts_count.get(val) != 1:
            continue
        removed.append(
            f"dawn_points_ghost {display!r} pts={val} (== dawn {dawn_pts[val]})"
        )
        del cleaned[key]

    by_pts: dict[int, list[str]] = defaultdict(list)
    for key, (_display, val) in cleaned.items():
        by_pts[val].append(key)
    for pts, keys in by_pts.items():
        if len(keys) <= 1:
            continue
        remaining = list(keys)
        changed = True
        while changed and len(remaining) > 1:
            changed = False
            ranked = sorted(
                remaining,
                key=lambda k: _display_quality(cleaned[k][0], k),
                reverse=True,
            )
            sole_pair = len(remaining) == 2 and not _is_round_score(pts)
            for i, keep in enumerate(ranked):
                if keep not in remaining:
                    continue
                for other in ranked[i + 1:]:
                    if other not in remaining:
                        continue
                    n_keep = cleaned[keep][0]
                    n_other = cleaned[other][0]
                    ratio = SequenceMatcher(None, keep, other).ratio()
                    junk_twin = (
                        _is_junk_ocr_name(n_other, other)
                        or _is_junk_ocr_name(n_keep, keep)
                    )
                    if not (sole_pair or junk_twin or ratio >= SAME_POINTS_NAME_RATIO):
                        continue
                    drop = other
                    if _display_quality(n_other, other) > _display_quality(n_keep, keep):
                        drop, keep = keep, other
                    removed.append(
                        f"same_points_ghost {cleaned[drop][0]!r} pts={pts} "
                        f"(kept {cleaned[keep][0]!r}, r={ratio:.2f})"
                    )
                    del cleaned[drop]
                    remaining.remove(drop)
                    changed = True
                    break
                if changed:
                    break

    keys = list(cleaned)
    for i, k1 in enumerate(keys):
        if k1 not in cleaned:
            continue
        for k2 in keys[i + 1:]:
            if k2 not in cleaned:
                continue
            ratio = SequenceMatcher(None, k1, k2).ratio()
            contained = (
                (k1 in k2 or k2 in k1)
                and min(len(k1), len(k2)) >= FUZZY_OPP_CONTAINMENT_MIN
            )
            if ratio < FUZZY_OPP_MERGE_RATIO and not contained:
                continue
            n1, v1 = cleaned[k1]
            n2, v2 = cleaned[k2]
            if v1 >= v2:
                removed.append(
                    f"fuzzy_merge {n2!r} pts={v2} into {n1!r} pts={v1} "
                    f"(r={ratio:.2f})"
                )
                del cleaned[k2]
            else:
                removed.append(
                    f"fuzzy_merge {n1!r} pts={v1} into {n2!r} pts={v2} "
                    f"(r={ratio:.2f})"
                )
                del cleaned[k1]
                break

    unclean = len(cleaned) > ALLIANCE_MAX_MEMBERS
    if removed:
        log(
            f"VS Opp {label}: removed {len(removed)} OCR ghosts/dupes → "
            f"{len(cleaned)} unique (max {ALLIANCE_MAX_MEMBERS})"
        )
        for line in removed:
            log(f"  drop {line}")
    if unclean:
        log(
            f"WARNUNG VS Opp {label}: {len(cleaned)} unique > "
            f"alliance max {ALLIANCE_MAX_MEMBERS} — day flagged unclean"
        )
    return cleaned, removed, unclean


def _daily_min(day: date, weeks: dict) -> int:
    if day.weekday() == 6:
        return 0
    iso = day.isocalendar()
    mode = weeks.get((iso.year, iso.week), {}).get("mode", "push")
    if day.weekday() >= 4 or mode == "push":
        return VS_DAILY_MIN
    return VS_SAVE_MIN


def _allocate_unnecessary(
    scores: dict[str, int],
    overkill: int,
    daily_min: int,
) -> dict[str, int]:
    """Weist Allianz-Überhang den höchsten Scores oberhalb daily_min zu."""
    out = {k: 0 for k in scores}
    remaining = max(0, overkill)
    for key, val in sorted(scores.items(), key=lambda x: -x[1]):
        if remaining <= 0:
            break
        room = max(0, val - daily_min)
        take = min(room, remaining)
        out[key] = take
        remaining -= take
    return out


def _week_dates(dates: list[str]) -> list[str]:
    if not dates:
        return []
    try:
        cur = date.fromisoformat(dates[-1]).isocalendar()[:2]
        return [d for d in dates if date.fromisoformat(d).isocalendar()[:2] == cur]
    except ValueError:
        return [dates[-1]]


def rebuild_vs_compare_sheet() -> None:
    names, _row_of, _role = read_members_base()
    member_keys = {name_key(n): n for n in names}
    active = read_active_member_keys()

    own_raw = _merge_prefix("vs_rang")
    opp_raw = _merge_prefix("vs_opp")
    dates = sorted(set(own_raw) | set(opp_raw))
    week_dates = _week_dates(dates)

    try:
        weeks = vs_weeks_index(fetch_dawn_daily_config())
    except Exception as exc:
        log(f"VS Compare: week config failed ({exc})")
        weeks = {}

    dawn_by_day: dict[str, dict[str, int]] = {}
    opp_by_day: dict[str, dict[str, tuple[str, int]]] = {}
    unclean_days: set[str] = set()
    for d in dates:
        own_d, _own_unmatched = _split_dawn_opp(own_raw.get(d, {}), member_keys)
        mix_d, mix_opp = _split_dawn_opp(opp_raw.get(d, {}), member_keys)
        dawn = dict(own_d)
        for k, v in mix_d.items():
            dawn[k] = max(dawn.get(k, 0), v)
        if len(dawn) > ALLIANCE_MAX_MEMBERS:
            log(
                f"WARNUNG VS DawN {d}: {len(dawn)} unique members > "
                f"alliance max {ALLIANCE_MAX_MEMBERS} — day flagged unclean"
            )
            unclean_days.add(d)
        cleaned_opp, _removed, opp_unclean = _clean_opponent_day(mix_opp, dawn, d)
        if opp_unclean or len(cleaned_opp) > ALLIANCE_MAX_MEMBERS:
            log(
                f"WARNUNG VS Opp {d}: {len(cleaned_opp)} after clean "
                f"> {ALLIANCE_MAX_MEMBERS} — day flagged unclean"
            )
            unclean_days.add(d)
        dawn_by_day[d] = dawn
        opp_by_day[d] = cleaned_opp

    _write_opponent_sheet(week_dates, opp_by_day)
    _write_compare_sheet(
        week_dates, dawn_by_day, opp_by_day, member_keys, active, weeks,
        unclean_days,
    )


def _write_opponent_sheet(
    week_dates: list[str],
    opp_by_day: dict[str, dict[str, tuple[str, int]]],
) -> None:
    names: dict[str, str] = {}
    for d in week_dates:
        for key, (display, _val) in opp_by_day.get(d, {}).items():
            names[key] = display
    dates_desc = list(reversed(week_dates))
    headers = ["Name", "Total"] + dates_desc
    rows = [headers]
    ranked: list[tuple[int, str, str]] = []
    for key, display in names.items():
        total = sum(opp_by_day.get(d, {}).get(key, ("", 0))[1] for d in week_dates)
        ranked.append((total, key, display))
    ranked.sort(reverse=True)
    for total, key, display in ranked:
        line = [display, total]
        for d in dates_desc:
            line.append(opp_by_day.get(d, {}).get(key, ("", 0))[1] or "")
        rows.append(line)

    ws = get_or_create_worksheet(VS_OPP_TAB, rows=max(len(rows) + 5, 40), cols=max(len(headers) + 2, 10))
    ws.clear()
    ws.update(
        values=rows,
        range_name=f"A1:{col_letter(len(headers))}{len(rows)}",
        value_input_option="USER_ENTERED",
    )
    time.sleep(1)
    format_header(ws, len(headers))
    set_column_widths(ws, [200, 110] + [110] * len(dates_desc))
    apply_number_format(ws, start_col=1, end_col=len(headers), n_rows=len(rows))
    log(f"{VS_OPP_TAB}: {len(rows) - 1} Gegner, {len(week_dates)} Tage")


def _write_compare_sheet(
    week_dates: list[str],
    dawn_by_day: dict[str, dict[str, int]],
    opp_by_day: dict[str, dict[str, tuple[str, int]]],
    member_keys: dict[str, str],
    active: set[str],
    weeks: dict,
    unclean_days: set[str] | None = None,
) -> None:
    unclean_days = unclean_days or set()
    dates_asc = list(week_dates)
    legend = [
        ["VS Compare", ""],
        ["Necessary", "Points that were needed to beat the opponent (Opponent + 1, capped at DawN)"],
        ["Unnecessary", "Points above the opponent — overkill that did not change the result"],
        ["Shortfall", "Points still needed when DawN lost the day"],
        ["Needed more", "Player below the daily min (Save 3.6M / Push 7.2M)"],
        ["Unclean", f"Unique members still > {ALLIANCE_MAX_MEMBERS} after OCR cleanup "
         "— counts shown, no Win/Loss"],
        [],
        ["Date", "DawN", "Opponent", "Delta", "Result", "Necessary", "Unnecessary", "Shortfall",
         "DawN #", "Opp #"],
    ]
    day_rows = []
    player_unnec: dict[str, dict[str, int]] = {d: {} for d in dates_asc}
    for d in dates_asc:
        dawn_scores = dawn_by_day.get(d, {})
        opp_scores = opp_by_day.get(d, {})
        dawn_sum = sum(dawn_scores.values())
        opp_sum = sum(v for _n, v in opp_scores.values())
        dawn_n = len(dawn_scores)
        opp_n = len(opp_scores)
        has_opp = bool(opp_scores)
        unclean = d in unclean_days
        delta = dawn_sum - opp_sum if has_opp else ""
        if not has_opp:
            result = "No opponent data"
            necessary = ""
            unnecessary = ""
            shortfall = ""
        elif unclean:
            result = f"Unclean (>{ALLIANCE_MAX_MEMBERS} members)"
            necessary = ""
            unnecessary = ""
            shortfall = ""
        elif dawn_sum > opp_sum:
            result = "Win"
            necessary = opp_sum + 1
            unnecessary = dawn_sum - opp_sum
            shortfall = 0
        elif dawn_sum < opp_sum:
            result = "Loss"
            necessary = dawn_sum
            unnecessary = 0
            shortfall = opp_sum - dawn_sum
        else:
            result = "Tie"
            necessary = dawn_sum
            unnecessary = 0
            shortfall = 0
        day = date.fromisoformat(d)
        dmin = _daily_min(day, weeks)
        if (
            has_opp and not unclean
            and isinstance(unnecessary, int) and unnecessary > 0
        ):
            player_unnec[d] = _allocate_unnecessary(dawn_scores, unnecessary, dmin)
        day_rows.append([
            d, dawn_sum, opp_sum if has_opp else "",
            delta, result, necessary, unnecessary, shortfall,
            dawn_n, opp_n if has_opp else "",
        ])

    legend.extend(day_rows)
    legend.append([])
    player_header = (
        ["Name", "Necessary", "Unnecessary", "Verdict"] + dates_asc
    )
    legend.append(player_header)

    all_members = set(active)
    for d in dates_asc:
        all_members |= set(dawn_by_day.get(d, {}))

    player_lines: list[list] = []
    for mk in all_members:
        display = member_keys.get(mk, mk)
        nec_sum = 0
        unn_sum = 0
        verdicts: list[str] = []
        day_vals: list = []
        for d in dates_asc:
            score = dawn_by_day.get(d, {}).get(mk, 0)
            day_vals.append(score if score else "")
            if score <= 0:
                continue
            dmin = _daily_min(date.fromisoformat(d), weeks)
            unn = player_unnec.get(d, {}).get(mk, 0)
            nec = max(0, score - unn)
            nec_sum += nec
            unn_sum += unn
            if dmin and score < dmin:
                verdicts.append("Needed more")
            elif unn > 0:
                verdicts.append("Unnecessary")
        if "Needed more" in verdicts and "Unnecessary" in verdicts:
            verdict = "Needed more + Unnecessary"
        elif "Needed more" in verdicts:
            verdict = "Needed more"
        elif "Unnecessary" in verdicts:
            verdict = "Unnecessary"
        elif nec_sum:
            verdict = "Necessary"
        else:
            verdict = ""
        player_lines.append([display, nec_sum or "", unn_sum or "", verdict] + day_vals)

    player_lines.sort(key=lambda r: int(r[2] or 0), reverse=True)
    all_rows = legend + player_lines
    n_cols = max(len(r) for r in all_rows)
    padded = [r + [""] * (n_cols - len(r)) for r in all_rows]

    ws = get_or_create_worksheet(VS_COMPARE_TAB, rows=max(len(padded) + 8, 80), cols=max(n_cols + 2, 12))
    ws.clear()
    ws.update(
        values=padded,
        range_name=f"A1:{col_letter(n_cols)}{len(padded)}",
        value_input_option="USER_ENTERED",
    )
    time.sleep(1)
    format_header(ws, n_cols)
    set_column_widths(ws, [200, 110, 110, 200] + [110] * max(0, n_cols - 4))
    apply_number_format(ws, start_col=1, end_col=n_cols, n_rows=len(padded))
    _format_compare_verdicts(ws, len(padded))
    log(f"{VS_COMPARE_TAB}: {len(day_rows)} Tage, {len(player_lines)} Spieler")


def _format_compare_verdicts(ws, n_rows: int) -> None:
    sheet_id = ws._properties["sheetId"]
    rng = {
        "sheetId": sheet_id,
        "startRowIndex": 1,
        "endRowIndex": max(n_rows, 2),
        "startColumnIndex": 3,
        "endColumnIndex": 5,
    }
    requests = [
        {
            "addConditionalFormatRule": {
                "index": 0,
                "rule": {
                    "ranges": [rng],
                    "booleanRule": {
                        "condition": {
                            "type": "TEXT_CONTAINS",
                            "values": [{"userEnteredValue": "Unnecessary"}],
                        },
                        "format": {
                            "backgroundColor": {"red": 1.0, "green": 0.82, "blue": 0.4},
                        },
                    },
                },
            }
        },
        {
            "addConditionalFormatRule": {
                "index": 1,
                "rule": {
                    "ranges": [rng],
                    "booleanRule": {
                        "condition": {
                            "type": "TEXT_CONTAINS",
                            "values": [{"userEnteredValue": "Needed more"}],
                        },
                        "format": {
                            "backgroundColor": {"red": 0.96, "green": 0.55, "blue": 0.55},
                        },
                    },
                },
            }
        },
        {
            "addConditionalFormatRule": {
                "index": 2,
                "rule": {
                    "ranges": [rng],
                    "booleanRule": {
                        "condition": {
                            "type": "TEXT_EQ",
                            "values": [{"userEnteredValue": "Win"}],
                        },
                        "format": {
                            "backgroundColor": {"red": 0.72, "green": 0.88, "blue": 0.64},
                        },
                    },
                },
            }
        },
        {
            "addConditionalFormatRule": {
                "index": 3,
                "rule": {
                    "ranges": [rng],
                    "booleanRule": {
                        "condition": {
                            "type": "TEXT_EQ",
                            "values": [{"userEnteredValue": "Loss"}],
                        },
                        "format": {
                            "backgroundColor": {"red": 0.96, "green": 0.55, "blue": 0.55},
                        },
                    },
                },
            }
        },
        {
            "addConditionalFormatRule": {
                "index": 4,
                "rule": {
                    "ranges": [rng],
                    "booleanRule": {
                        "condition": {
                            "type": "TEXT_EQ",
                            "values": [{"userEnteredValue": "Necessary"}],
                        },
                        "format": {
                            "backgroundColor": {"red": 0.72, "green": 0.88, "blue": 0.64},
                        },
                    },
                },
            }
        },
    ]
    try:
        get_spreadsheet().batch_update({"requests": requests})
    except Exception as exc:
        log(f"VS Compare format failed: {exc}")
