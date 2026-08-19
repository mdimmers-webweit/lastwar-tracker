#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""src/analyze/activity.py — Aktivitäts-KPI aus VS, Saison, Kills und Spende.

Gewichte und VS-Schwelle kommen aus der Dashboard-Legende (Spalten N:O).
Der R4/R5-Bonus bleibt fest im Code.
"""

import json
import re
import urllib.request
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from src.analyze.base import get_or_create_worksheet, get_spreadsheet, log, name_key
from src.analyze.season_contributions import SEASON_CATEGORIES

LEADERSHIP_ROLES = {"R4", "R5"}
LEADERSHIP_BONUS = 0.30
LEADERSHIP_LABEL = "R4/R5 Bonus"
LEADERSHIP_VALUE = "score + 30 points (fixed)"

KPI_WEIGHT_KILLS = 0.15
KPI_WEIGHT_DONATIONS = 0.20
KPI_WEIGHT_SEASON = 0.35
KPI_WEIGHT_VS = 0.30

VS_DAILY_MIN = 7_200_000
VS_SAVE_MIN = 3_600_000
VS_OUTLIER_MAX = 12_000_000
VS_WEEK_CONFIG_URL = "https://lastwar-dawn-important-links.pages.dev/config.json"

SEASON_SHEETS = {cat["tab"]: cat["weight"] for cat in SEASON_CATEGORIES}

LEGEND_ITEMS = [
    ("KPI Kills", "weight_kills", KPI_WEIGHT_KILLS, "percent"),
    ("KPI Donations", "weight_donations", KPI_WEIGHT_DONATIONS, "percent"),
    ("KPI Season", "weight_season", KPI_WEIGHT_SEASON, "percent"),
    ("KPI VS", "weight_vs", KPI_WEIGHT_VS, "percent"),
    ("VS min (Fri–Sat / Push)", "vs_min_daily", VS_DAILY_MIN, "points"),
    ("VS min (Save Mon–Thu)", "vs_min_save", VS_SAVE_MIN, "points"),
    ("VS outlier max", "vs_outlier_max", VS_OUTLIER_MAX, "points"),
    ("Season Mutual Assistance", "season_support", 0.20, "percent"),
    ("Season Clean Up", "season_cleanup", 0.20, "percent"),
    ("Season Conquest", "season_conquest", 0.30, "percent"),
    ("Season Defeat", "season_defeat", 0.30, "percent"),
]

LEGEND_LABEL_ALIASES = {
    "vsdailytarget": "vs_min_daily",
    "vstaglichinklfrsa": "vs_min_daily",
    "kpispende": "weight_donations",
    "kpisaison": "weight_season",
    "saisonunterstutzung": "season_support",
    "saisonaufraumen": "season_cleanup",
    "saisoneroberung": "season_conquest",
    "saisoneliminierung": "season_defeat",
}

SEASON_TAB_KEYS = {cat["tab"]: f"season_{cat['key']}" for cat in SEASON_CATEGORIES}


def _digits_int(val) -> int:
    return int("".join(c for c in str(val) if c.isdigit()) or 0)


def _parse_percent(raw) -> float | None:
    text = str(raw).strip().replace(" ", "").replace("%", "")
    text = text.replace(",", ".")
    if not text:
        return None
    try:
        value = float(text)
    except ValueError:
        return None
    if value > 1:
        value /= 100.0
    if value < 0:
        return None
    return value


def _parse_points(raw) -> int | None:
    text = str(raw).strip()
    if not text:
        return None
    text = re.sub(r"=.*", "", text).strip()
    lowered = text.lower().replace(" ", "")
    if "mio" in lowered or re.search(r"\d[,.]?\d*m$", lowered):
        numeric = re.sub(r"[^0-9,.]", "", text)
        if "," in numeric and "." in numeric:
            numeric = numeric.replace(".", "").replace(",", ".")
        elif "," in numeric:
            numeric = numeric.replace(",", ".")
        try:
            return int(float(numeric) * 1_000_000)
        except ValueError:
            return None
    digits = "".join(c for c in text if c.isdigit())
    return int(digits) if digits else None


def _normalize(weights: dict[str, float]) -> dict[str, float]:
    total = sum(weights.values())
    if total <= 0:
        return weights
    return {key: value / total for key, value in weights.items()}


def _legend_key_for_label(label: str) -> str | None:
    key = name_key(label)
    if not key:
        return None
    for item_label, item_key, _default, _kind in LEGEND_ITEMS:
        if name_key(item_label) == key:
            return item_key
    return LEGEND_LABEL_ALIASES.get(key)


def _legend_values_by_key(dashboard_rows: list[list[str]]) -> dict[str, str]:
    mapped: dict[str, str] = {}
    for row in dashboard_rows:
        if len(row) < 15:
            continue
        item_key = _legend_key_for_label(row[13].strip())
        if item_key:
            mapped[item_key] = row[14].strip()
    return mapped


def _read_legend_config(dashboard_rows: list[list[str]] | None = None) -> dict:
    if dashboard_rows is None:
        dashboard_rows = get_or_create_worksheet("Dashboard").get_all_values()
    mapped = _legend_values_by_key(dashboard_rows)
    config = {
        "weight_kills": KPI_WEIGHT_KILLS,
        "weight_donations": KPI_WEIGHT_DONATIONS,
        "weight_season": KPI_WEIGHT_SEASON,
        "weight_vs": KPI_WEIGHT_VS,
        "vs_min_daily": VS_DAILY_MIN,
        "vs_min_save": VS_SAVE_MIN,
        "vs_outlier_max": VS_OUTLIER_MAX,
        "season_support": 0.20,
        "season_cleanup": 0.20,
        "season_conquest": 0.30,
        "season_defeat": 0.30,
    }
    for label, key, default, kind in LEGEND_ITEMS:
        raw = mapped.get(key, "")
        parsed = _parse_percent(raw) if kind == "percent" else _parse_points(raw)
        if kind == "points" and parsed is not None and parsed < 100_000:
            parsed = None
        if parsed is None:
            if raw:
                log(f"Legend '{label}' invalid ({raw!r}) – default {default}")
            config[key] = default
        else:
            config[key] = parsed
    return config


def ensure_legend(ws) -> None:
    """Writes legend labels and defaults. Values in O stay editable, matched by label."""
    values = ws.get_all_values()
    mapped = _legend_values_by_key(values)
    rows_out = [["Legend", "Value"]]
    for label, key, default, kind in LEGEND_ITEMS:
        existing = mapped.get(key, "")
        if kind == "percent":
            parsed = _parse_percent(existing)
            value = parsed if parsed is not None else default
        else:
            parsed = _parse_points(existing)
            if parsed is not None and parsed < 100_000:
                parsed = None
            value = parsed if parsed is not None else int(default)
        rows_out.append([label, value])
    rows_out.append([LEADERSHIP_LABEL, LEADERSHIP_VALUE])
    ws.update(
        values=rows_out,
        range_name=f"N1:O{len(rows_out)}",
        value_input_option="USER_ENTERED",
    )
    ws.batch_clear([f"N{len(rows_out) + 1}:O{len(rows_out) + 2}"])
    try:
        sheet_id = ws._properties["sheetId"]
        get_spreadsheet().batch_update({"requests": [
            {
                "repeatCell": {
                    "range": {
                        "sheetId": sheet_id,
                        "startRowIndex": 1, "endRowIndex": 5,
                        "startColumnIndex": 14, "endColumnIndex": 15,
                    },
                    "cell": {"userEnteredFormat": {
                        "numberFormat": {"type": "PERCENT", "pattern": "0%"},
                    }},
                    "fields": "userEnteredFormat.numberFormat",
                }
            },
            {
                "repeatCell": {
                    "range": {
                        "sheetId": sheet_id,
                        "startRowIndex": 5, "endRowIndex": 8,
                        "startColumnIndex": 14, "endColumnIndex": 15,
                    },
                    "cell": {"userEnteredFormat": {
                        "numberFormat": {"type": "NUMBER", "pattern": "#,##0"},
                    }},
                    "fields": "userEnteredFormat.numberFormat",
                }
            },
            {
                "repeatCell": {
                    "range": {
                        "sheetId": sheet_id,
                        "startRowIndex": 8, "endRowIndex": 12,
                        "startColumnIndex": 14, "endColumnIndex": 15,
                    },
                    "cell": {"userEnteredFormat": {
                        "numberFormat": {"type": "PERCENT", "pattern": "0%"},
                    }},
                    "fields": "userEnteredFormat.numberFormat",
                }
            },
        ]})
    except Exception as exc:
        log(f"Legend format failed: {exc}")


def vs_helper_rows(vs_week: dict) -> list[list]:
    last_date = (
        '=IFERROR(LET(t;VS!$D$1;'
        'IF(ISNUMBER(t);t;DATE(VALUE(LEFT(t;4));VALUE(MID(t;6;2));VALUE(RIGHT(t;2)))));"")'
    )
    mode = vs_week.get("mode") or "push"
    week_max = int(vs_week.get("max") or VS_OUTLIER_MAX)
    return [
        ["KillsMaxGain", kills_max_gain_formula()],
        ["VSLastDate", last_date],
        ["VSWeekday", '=IF($Q$2="";"";WEEKDAY($Q$2;2))'],
        ["VSWeekMode", mode],
        ["VSMinToday", (
            '=IF(OR($Q$3="";$Q$3=7);0;'
            'IF(OR($Q$3>=5;LOWER($Q$4)="push");$O$6;$O$7))'
        )],
        ["VSWeekMax", week_max],
    ]


def compute_vs_flags() -> dict[str, str]:
    """Read VS tab and return per-player weekly summary flags.

    Returns a dict mapping name_key → flag string like
    "OK", "2/5 below", "1/5 over", "1/5 below, 1/5 over", or "".
    """
    from src.analyze.base import get_or_create_worksheet

    ws = get_or_create_worksheet("VS")
    all_vals = ws.get_all_values()
    if len(all_vals) < 2:
        return {}

    headers = all_vals[0]

    cur_week_cols: list[int] = []
    cur_week_dates: list[date] = []
    if len(headers) > 3:
        last_date_str = headers[3]
        try:
            last_day = date.fromisoformat(last_date_str)
            cur_iso = last_day.isocalendar()[:2]
        except ValueError:
            cur_iso = None

        for ci in range(3, len(headers)):
            try:
                d = date.fromisoformat(headers[ci])
            except ValueError:
                continue
            if cur_iso and d.isocalendar()[:2] == cur_iso:
                cur_week_cols.append(ci)
                cur_week_dates.append(d)

    if not cur_week_cols:
        return {}

    try:
        dawn_cfg = fetch_dawn_daily_config()
        weeks = vs_weeks_index(dawn_cfg)
    except Exception:
        weeks = {}

    day_thresholds: list[tuple[int, int]] = []
    for d in cur_week_dates:
        iso = d.isocalendar()
        week_mode = weeks.get((iso.year, iso.week), {}).get("mode", "push")
        week_max = weeks.get((iso.year, iso.week), {}).get("max", VS_OUTLIER_MAX)
        if d.weekday() == 6:
            day_thresholds.append((0, 0))
            continue
        if d.weekday() >= 4 or week_mode == "push":
            day_thresholds.append((VS_DAILY_MIN, 0))
        else:
            day_thresholds.append((VS_SAVE_MIN, week_max))

    flags: dict[str, str] = {}
    for row in all_vals[1:]:
        raw_name = row[0].strip() if row else ""
        if raw_name.startswith("="):
            ref = raw_name
            mk = None
            for r2 in all_vals[1:]:
                if r2[0] == ref:
                    mk = name_key(r2[0])
                    break
            mk = name_key(raw_name.split("!")[-1]) if not mk else mk
        else:
            mk = name_key(raw_name)
        if not mk:
            continue

        n_days = 0
        n_below = 0
        n_over = 0
        for j, ci in enumerate(cur_week_cols):
            t_min, t_max = day_thresholds[j]
            if t_min <= 0:
                continue
            val = _digits_int(row[ci]) if ci < len(row) else 0
            if val <= 0:
                continue
            n_days += 1
            if val < t_min:
                n_below += 1
            elif t_max > 0 and val > t_max:
                n_over += 1

        if n_days == 0:
            flags[mk] = ""
            continue

        parts = []
        if n_below:
            parts.append(f"{n_below}/{n_days} below")
        if n_over:
            parts.append(f"{n_over}/{n_days} over")
        flags[mk] = ", ".join(parts) if parts else "OK"

    return flags


def ensure_vs_flag_formatting(ws, n_rows: int) -> None:
    """Conditional colors on VS Flag: red for 'below', orange for 'over', green for 'OK'."""
    sheet_id = ws._properties["sheetId"]
    end_row = max(n_rows, 2)
    flag_range = {
        "sheetId": sheet_id,
        "startRowIndex": 1,
        "endRowIndex": end_row,
        "startColumnIndex": 12,
        "endColumnIndex": 13,
    }
    requests = []
    try:
        meta = get_spreadsheet().fetch_sheet_metadata()
        for sheet in meta.get("sheets", []):
            if sheet.get("properties", {}).get("sheetId") != sheet_id:
                continue
            for idx in range(len(sheet.get("conditionalFormats", [])) - 1, -1, -1):
                rule = sheet["conditionalFormats"][idx]
                for rng in rule.get("ranges", []):
                    if rng.get("startColumnIndex") == 12 and rng.get("endColumnIndex") == 13:
                        requests.append({
                            "deleteConditionalFormatRule": {
                                "sheetId": sheet_id,
                                "index": idx,
                            }
                        })
                        break
    except Exception as exc:
        log(f"VS Flag format lookup failed: {exc}")
    requests.extend([
        {
            "addConditionalFormatRule": {
                "index": 0,
                "rule": {
                    "ranges": [flag_range],
                    "booleanRule": {
                        "condition": {
                            "type": "CUSTOM_FORMULA",
                            "values": [{"userEnteredValue": '=REGEXMATCH(M2;"below")'}],
                        },
                        "format": {
                            "backgroundColor": {"red": 0.96, "green": 0.55, "blue": 0.55},
                            "textFormat": {"bold": True},
                        },
                    },
                },
            }
        },
        {
            "addConditionalFormatRule": {
                "index": 1,
                "rule": {
                    "ranges": [flag_range],
                    "booleanRule": {
                        "condition": {
                            "type": "CUSTOM_FORMULA",
                            "values": [{"userEnteredValue": '=REGEXMATCH(M2;"over")'}],
                        },
                        "format": {
                            "backgroundColor": {"red": 1.0, "green": 0.82, "blue": 0.4},
                            "textFormat": {"bold": True},
                        },
                    },
                },
            }
        },
        {
            "addConditionalFormatRule": {
                "index": 2,
                "rule": {
                    "ranges": [flag_range],
                    "booleanRule": {
                        "condition": {
                            "type": "TEXT_EQ",
                            "values": [{"userEnteredValue": "OK"}],
                        },
                        "format": {
                            "backgroundColor": {"red": 0.72, "green": 0.88, "blue": 0.64},
                        },
                    },
                },
            }
        },
    ])
    try:
        get_spreadsheet().batch_update({"requests": requests})
    except Exception as exc:
        log(f"VS Flag format failed: {exc}")


def _r4_bonus_formula(r: int) -> str:
    return f'IF(OR($A{r}="R4";$A{r}="R5");0,3;0)'


def _season_raw_formula(r: int) -> str:
    parts = []
    for offset, cat in enumerate(SEASON_CATEGORIES):
        o_row = 9 + offset
        tab = cat["tab"]
        parts.append(
            f"IFERROR($O${o_row}/SUM($O$9:$O$12)*"
            f"IFERROR(INDEX('{tab}'!$B$2:$B$500;MATCH($B{r};'{tab}'!$A$2:$A$500;0))/"
            f"MAX('{tab}'!$B$2:$B$500);0);0)"
        )
    return "+".join(parts)


def saisonactivity_formula(r: int) -> str:
    return f"=MIN(1;{_season_raw_formula(r)}+{_r4_bonus_formula(r)})"


def kills_max_gain_formula() -> str:
    return (
        '=MAX(0;ARRAYFORMULA(IF(Kills!$A$2:$A$200="";0;IFERROR('
        'INDEX(Kills!$B$2:$ZZ$200;ROW(Kills!$A$2:$A$200)-1;MATCH(2;1/(Kills!$B$1:$ZZ$1<>"")))-'
        'INDEX(Kills!$B$2:$ZZ$200;ROW(Kills!$A$2:$A$200)-1;MATCH(2;1/(Kills!$B$1:$ZZ$1<>""))-1)'
        ';0))))'
    )


def activity_formula(r: int) -> str:
    kills = (
        f"IFERROR(MAX(0;"
        f"INDEX(FILTER(Kills!B:ZZ;Kills!A:A=$B{r});1;MATCH(2;1/(Kills!B$1:ZZ$1<>\"\")))-"
        f"INDEX(FILTER(Kills!B:ZZ;Kills!A:A=$B{r});1;MATCH(2;1/(Kills!B$1:ZZ$1<>\"\"))-1)"
        f")/$Q$1;0)"
    )
    donations = (
        f"IFERROR(INDEX(Donations!$B$2:$B$500;MATCH($B{r};Donations!$A$2:$A$500;0))/"
        f"MAX(Donations!$B$2:$B$500);0)"
    )
    vs = (
        f"IF($Q$5<=0;0;MIN(1;IFERROR("
        f"INDEX(VS!$B$2:$B$500;MATCH($B{r};VS!$A$2:$A$500;0))/$Q$5;0)))"
    )
    season = _season_raw_formula(r)
    return (
        f"=MIN(1;"
        f"$O$2/SUM($O$2:$O$5)*{kills}+"
        f"$O$3/SUM($O$2:$O$5)*{donations}+"
        f"$O$4/SUM($O$2:$O$5)*({season})+"
        f"$O$5/SUM($O$2:$O$5)*{vs}+"
        f"{_r4_bonus_formula(r)})"
    )


def _role_by_key(dashboard_rows: list[list[str]]) -> dict[str, str]:
    return {
        name_key(row[1].strip()): row[0].strip()
        for row in dashboard_rows[1:]
        if len(row) > 1 and row[1].strip()
    }


def _relative_to_max(values: dict[str, int]) -> tuple[dict[str, int], int]:
    max_value = max((val for val in values.values() if val > 0), default=0)
    return values, max_value


def _ratio(current: int, maximum: int) -> float:
    if maximum <= 0 or current <= 0:
        return 0.0
    return min(current / maximum, 1.0)


def _load_named_latest(tab: str, value_col: int) -> dict[str, int]:
    ws = get_or_create_worksheet(tab)
    values = ws.get_all_values()
    out: dict[str, int] = {}
    for row in values[1:]:
        if len(row) <= max(0, value_col):
            continue
        name = row[0].strip()
        key = name_key(name)
        val = _digits_int(row[value_col])
        if not key or val <= 0:
            continue
        out[key] = max(out.get(key, 0), val)
    return out


def _load_kills_weekly_gain() -> dict[str, int]:
    ws = get_or_create_worksheet("Kills")
    values = ws.get_all_values()
    if len(values) < 2 or len(values[0]) < 3:
        return {}
    out: dict[str, int] = {}
    for row in values[1:]:
        name = row[0].strip() if row else ""
        key = name_key(name)
        if not key:
            continue
        latest = _digits_int(row[-1]) if len(row) >= 2 else 0
        previous = _digits_int(row[-2]) if len(row) >= 3 else 0
        gain = max(latest - previous, 0)
        if gain > 0:
            out[key] = max(out.get(key, 0), gain)
    return out


def _kpi_game_date() -> date:
    now = datetime.now(ZoneInfo("Europe/Berlin"))
    reset = 4 if now.dst() else 3
    if now.hour < reset:
        return (now - timedelta(days=1)).date()
    return now.date()


def _vs_sheet_latest_date() -> date | None:
    headers = get_or_create_worksheet("VS").row_values(1)
    if len(headers) < 4:
        return None
    try:
        return date.fromisoformat(headers[3].strip())
    except ValueError:
        return None


def fetch_dawn_daily_config() -> dict:
    request = urllib.request.Request(
        VS_WEEK_CONFIG_URL,
        headers={"User-Agent": "lastwar-tracker"},
    )
    with urllib.request.urlopen(request, timeout=15) as resp:
        return json.loads(resp.read().decode())


def vs_weeks_index(cfg: dict) -> dict[tuple[int, int], dict]:
    out: dict[tuple[int, int], dict] = {}
    for item in cfg.get("vsWeeks") or []:
        try:
            year = int(item.get("year"))
            week = int(item.get("week"))
        except (TypeError, ValueError):
            continue
        mode = str(item.get("mode") or "push").strip().lower()
        if mode not in ("save", "push"):
            mode = "push"
        max_points = _parse_points(item.get("max")) or VS_OUTLIER_MAX
        if max_points < 100_000:
            max_points = VS_OUTLIER_MAX
        out[(year, week)] = {"year": year, "week": week, "mode": mode, "max": max_points}
    return out


def load_vs_week(for_date: date | None = None) -> dict:
    day = for_date or _vs_sheet_latest_date() or _kpi_game_date()
    iso = day.isocalendar()
    fallback = {
        "year": iso.year,
        "week": iso.week,
        "mode": "push",
        "max": VS_OUTLIER_MAX,
        "found": False,
    }
    try:
        idx = vs_weeks_index(fetch_dawn_daily_config())
    except Exception as exc:
        log(f"VS week config fetch failed: {exc}")
        return fallback
    found = idx.get((iso.year, iso.week))
    if not found:
        log(f"No VS week entry for {iso.year}-W{iso.week:02d} – default push")
        return fallback
    found = dict(found)
    found["found"] = True
    log(f"VS week {iso.year}-W{iso.week:02d}: {found['mode']} max={found['max']}")
    return found


def _vs_min_for_day(day: date, week_mode: str, config: dict) -> int:
    if day.weekday() == 6:
        return 0
    if day.weekday() >= 4 or week_mode == "push":
        return int(config["vs_min_daily"])
    return int(config["vs_min_save"])


def _load_vs_week_scores(config: dict, weeks: dict[tuple[int, int], dict]) -> dict[str, float]:
    ws = get_or_create_worksheet("VS")
    values = ws.get_all_values()
    daily_min = int(config["vs_min_daily"])
    if len(values) < 2 or daily_min <= 0:
        return {}

    dated_cols: list[tuple[int, date]] = []
    for idx, header in enumerate(values[0]):
        try:
            dated_cols.append((idx, date.fromisoformat(header.strip())))
        except ValueError:
            continue
    if not dated_cols:
        return {}

    current_week = max(d for _idx, d in dated_cols).isocalendar()[:2]
    week_cols = [(idx, day) for idx, day in dated_cols if day.isocalendar()[:2] == current_week]
    if not week_cols:
        return {}

    scores: dict[str, list[float]] = {}
    for row in values[1:]:
        name = row[0].strip() if row else ""
        key = name_key(name)
        if not key:
            continue
        day_scores: list[float] = []
        for col_idx, day in week_cols:
            iso = day.isocalendar()
            week_mode = weeks.get((iso.year, iso.week), {}).get("mode", "push")
            min_req = _vs_min_for_day(day, week_mode, config)
            if min_req <= 0:
                continue
            points = _digits_int(row[col_idx]) if col_idx < len(row) else 0
            day_scores.append(min(points / min_req, 1.0))
        if day_scores:
            scores[key] = day_scores
    return {key: sum(vals) / len(vals) for key, vals in scores.items()}


def _season_weights(config: dict) -> dict[str, float]:
    return _normalize({
        tab: float(config.get(key, SEASON_SHEETS[tab]))
        for tab, key in SEASON_TAB_KEYS.items()
    })


def _season_score(player_key: str,
                  latest_by_sheet: dict[str, dict[str, int]],
                  max_by_sheet: dict[str, int],
                  season_weights: dict[str, float]) -> float:
    score = 0.0
    for tab, weight in season_weights.items():
        score += weight * _ratio(
            latest_by_sheet.get(tab, {}).get(player_key, 0),
            max_by_sheet.get(tab, 0),
        )
    return score


def load_season_latest() -> tuple[dict[str, dict[str, int]], dict[str, int]]:
    latest_by_sheet: dict[str, dict[str, int]] = {}
    max_by_sheet: dict[str, int] = {}
    for tab in SEASON_SHEETS:
        latest, maximum = _relative_to_max(_load_named_latest(tab, 1))
        latest_by_sheet[tab] = latest
        max_by_sheet[tab] = maximum
    return latest_by_sheet, max_by_sheet


def load_activity_inputs() -> dict:
    dashboard_rows = get_or_create_worksheet("Dashboard").get_all_values()
    config = _read_legend_config(dashboard_rows)
    role_by_key = _role_by_key(dashboard_rows)
    season_latest, season_max = load_season_latest()
    kills, kills_max = _relative_to_max(_load_kills_weekly_gain())
    donations, donations_max = _relative_to_max(_load_named_latest("Donations", 1))
    try:
        weeks = vs_weeks_index(fetch_dawn_daily_config())
    except Exception as exc:
        log(f"VS week config fetch failed: {exc}")
        weeks = {}
    vs_scores = _load_vs_week_scores(config, weeks)
    return {
        "config": config,
        "season_weights": _season_weights(config),
        "role_by_key": role_by_key,
        "season_latest": season_latest,
        "season_max": season_max,
        "kills": kills,
        "kills_max": kills_max,
        "donations": donations,
        "donations_max": donations_max,
        "vs_scores": vs_scores,
    }


def _with_leadership_bonus(role: str, score: float) -> float:
    if role in LEADERSHIP_ROLES:
        return min(score + LEADERSHIP_BONUS, 1.0)
    return score


def season_activity(role: str, name: str, inputs: dict) -> float:
    return _with_leadership_bonus(
        role,
        _season_score(
            name_key(name),
            inputs["season_latest"],
            inputs["season_max"],
            inputs["season_weights"],
        ),
    )


def activity_kpi(role: str, name: str, inputs: dict) -> float:
    player_key = name_key(name)
    config = inputs["config"]
    season = _season_score(
        player_key,
        inputs["season_latest"],
        inputs["season_max"],
        inputs["season_weights"],
    )
    kills = _ratio(inputs["kills"].get(player_key, 0), inputs["kills_max"])
    donations = _ratio(inputs["donations"].get(player_key, 0), inputs["donations_max"])
    vs = inputs["vs_scores"].get(player_key, 0.0)
    kpi_weights = _normalize({
        "kills": float(config["weight_kills"]),
        "donations": float(config["weight_donations"]),
        "season": float(config["weight_season"]),
        "vs": float(config["weight_vs"]),
    })
    score = (
        kpi_weights["kills"] * kills
        + kpi_weights["donations"] * donations
        + kpi_weights["season"] * season
        + kpi_weights["vs"] * vs
    )
    return _with_leadership_bonus(role, score)
