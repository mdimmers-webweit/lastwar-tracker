#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""src/analyze/activity.py — Aktivitäts-KPI aus VS, Saison, Kills und Spende.

Gewichte und VS-Schwellen kommen aus dem Sheet-Tab „Config“ (Spalten A:B).
Der R4/R5-Bonus bleibt fest im Code.
"""

import json
import re
import urllib.request
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from src.analyze.base import (
    get_or_create_worksheet,
    get_spreadsheet,
    log,
    name_key,
    read_members_base,
)

CONFIG_TAB = "Config"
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
# Save/Economy: Mo–Do-Tagesminimum (kein Outlier-/Over-Cap).
VS_SAVE_MIN = 7_200_000
# Fr–Sa in Save/Economy: offen (kein under / kein over) — siehe _vs_min_for_day.
# Legacy push JSON ``max`` value that must never become an elevated push min.
_LEGACY_SAVE_12M = 12_000_000
VS_WEEK_CONFIG_URL = "https://lastwar-dawn-important-links.pages.dev/config.json"
VS_WEEKS_LOCAL = (
    Path(__file__).resolve().parents[2] / "dawn-dashboard" / "data" / "vs_weeks.json"
)

SEASON_SHEETS = {cat["tab"]: cat["weight"] for cat in SEASON_CATEGORIES}

LEGEND_ITEMS = [
    ("KPI Kills", "weight_kills", KPI_WEIGHT_KILLS, "percent"),
    ("KPI Donations", "weight_donations", KPI_WEIGHT_DONATIONS, "percent"),
    ("KPI Season", "weight_season", KPI_WEIGHT_SEASON, "percent"),
    ("KPI VS", "weight_vs", KPI_WEIGHT_VS, "percent"),
    ("VS min (Fri–Sat / Push)", "vs_min_daily", VS_DAILY_MIN, "points"),
    ("VS min (Save Mo–Do)", "vs_min_save", VS_SAVE_MIN, "points"),
    ("Season Crystal Gold", "season_crystal", 0.40, "percent"),
    ("Season Conquest", "season_conquest", 0.30, "percent"),
    ("Season Kills", "season_defeat", 0.30, "percent"),
]

LEGEND_LABEL_ALIASES = {
    "vsdailytarget": "vs_min_daily",
    "vstaglichinklfrsa": "vs_min_daily",
    "vsminsavemonthu": "vs_min_save",
    "kpispende": "weight_donations",
    "kpisaison": "weight_season",
    "saisonkristallgold": "season_crystal",
    "saisoneroberung": "season_conquest",
    "saisoneliminierung": "season_defeat",
    "saisonkills": "season_defeat",
    "seasondefeat": "season_defeat",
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


def _legend_values_by_key(rows: list[list[str]]) -> dict[str, str]:
    mapped: dict[str, str] = {}
    for row in rows:
        if len(row) >= 2:
            label = row[0].strip()
            if label and label.lower() not in ("legend", "value"):
                item_key = _legend_key_for_label(label)
                if item_key:
                    mapped[item_key] = row[1].strip()
        if len(row) >= 15:
            item_key = _legend_key_for_label(row[13].strip())
            if item_key:
                mapped[item_key] = row[14].strip()
    return mapped


def _config_has_legend_rows(values: list[list[str]]) -> bool:
    for row in values:
        if len(row) >= 2 and _legend_key_for_label(row[0].strip()):
            return True
    return False


def _legend_rows_from_mapped(mapped: dict[str, str]) -> list[list]:
    rows_out = [["Legend", "Value"]]
    for label, key, default, kind in LEGEND_ITEMS:
        # VS-Tagesquoten fest — Sheet darf nicht alte Blankett-Caps wiederbeleben.
        if key == "vs_min_daily":
            rows_out.append([label, int(VS_DAILY_MIN)])
            continue
        if key == "vs_min_save":
            rows_out.append([label, int(VS_SAVE_MIN)])
            continue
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
    return rows_out


def _apply_config_legend_formatting(ws) -> None:
    try:
        sheet_id = ws._properties["sheetId"]
        get_spreadsheet().batch_update({"requests": [
            {
                "repeatCell": {
                    "range": {
                        "sheetId": sheet_id,
                        "startRowIndex": 1, "endRowIndex": 5,
                        "startColumnIndex": 1, "endColumnIndex": 2,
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
                        "startRowIndex": 5, "endRowIndex": 7,
                        "startColumnIndex": 1, "endColumnIndex": 2,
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
                        "startRowIndex": 7, "endRowIndex": 11,
                        "startColumnIndex": 1, "endColumnIndex": 2,
                    },
                    "cell": {"userEnteredFormat": {
                        "numberFormat": {"type": "PERCENT", "pattern": "0%"},
                    }},
                    "fields": "userEnteredFormat.numberFormat",
                }
            },
        ]})
    except Exception as exc:
        log(f"Config-Legend-Format fehlgeschlagen: {exc}")


def load_config_rows() -> list[list[str]]:
    ws = get_or_create_worksheet(CONFIG_TAB, rows=30, cols=4)
    values = ws.get_all_values()
    if not _config_has_legend_rows(values):
        ensure_config_legend(ws)
        values = ws.get_all_values()
    return values


def _read_legend_config(config_rows: list[list[str]] | None = None) -> dict:
    if config_rows is None:
        config_rows = load_config_rows()
    mapped = _legend_values_by_key(config_rows)
    config = {
        "weight_kills": KPI_WEIGHT_KILLS,
        "weight_donations": KPI_WEIGHT_DONATIONS,
        "weight_season": KPI_WEIGHT_SEASON,
        "weight_vs": KPI_WEIGHT_VS,
        "vs_min_daily": VS_DAILY_MIN,
        "vs_min_save": VS_SAVE_MIN,
        "season_crystal": 0.40,
        "season_conquest": 0.30,
        "season_defeat": 0.30,
    }
    for label, key, default, kind in LEGEND_ITEMS:
        if key == "vs_min_daily":
            config[key] = int(VS_DAILY_MIN)
            continue
        if key == "vs_min_save":
            config[key] = int(VS_SAVE_MIN)
            continue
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


def ensure_config_legend(ws=None) -> None:
    """Schreibt KPI-Legende nach Config A:B; bestehende Werte bleiben per Label erhalten."""
    if ws is None:
        ws = get_or_create_worksheet(CONFIG_TAB, rows=30, cols=4)
    values = ws.get_all_values()
    mapped = _legend_values_by_key(values)
    rows_out = _legend_rows_from_mapped(mapped)
    ws.update(
        values=rows_out,
        range_name=f"A1:B{len(rows_out)}",
        value_input_option="USER_ENTERED",
    )
    ws.batch_clear([f"A{len(rows_out) + 1}:B{len(rows_out) + 5}"])
    _apply_config_legend_formatting(ws)


def ensure_legend(ws=None) -> None:
    """Legacy-Alias: schreibt nur noch in den Config-Tab (``ws`` wird ignoriert)."""
    ensure_config_legend()


def vs_helper_rows(vs_week: dict) -> list[list]:
    last_date = (
        '=IFERROR(LET(t;VS!$D$1;'
        'IF(ISNUMBER(t);t;DATE(VALUE(LEFT(t;4));VALUE(MID(t;6;2));VALUE(RIGHT(t;2)))));"")'
    )
    mode = vs_week.get("mode") or "push"
    rows = [
        ["KillsMaxGain", kills_max_gain_formula()],
        ["VSLastDate", last_date],
        ["VSWeekday", '=IF($Q$2="";"";WEEKDAY($Q$2;2))'],
        ["VSWeekMode", mode],
        ["VSMinToday", (
            # Q3=WEEKDAY(,2): 1=Mo … 5=Fr 6=Sa 7=So.
            # Save: Mo–Do=O7 (7.2M), Fr–Sa offen; Push: O6.
            '=IF(OR($Q$3="";$Q$3=7);0;'
            'IF(LOWER($Q$4)="save";'
            'IF($Q$3>=5;0;$O$7);'
            '$O$6))'
        )],
    ]
    if mode == "push":
        effective_min = int(vs_week.get("elevated_min") or VS_DAILY_MIN)
        rows.append(["VSWeekMin", effective_min])
    else:
        rows.append(["VSWeekMin", int(VS_SAVE_MIN)])
    return rows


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

    legend = {
        "vs_min_daily": VS_DAILY_MIN,
        "vs_min_save": VS_SAVE_MIN,
    }
    day_thresholds: list[tuple[int, int]] = []
    for d in cur_week_dates:
        iso = d.isocalendar()
        week_entry = weeks.get((iso.year, iso.week), {})
        week_mode = week_entry.get("mode", "push")
        if d.weekday() == 6:
            day_thresholds.append((0, 0))
            continue
        min_req = _vs_min_for_day(d, week_mode, legend, week_entry)
        # Save/Economy: kein Over-Cap (nur under unter Tagesmin); Fr–Sa offen.
        day_thresholds.append((min_req, 0))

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
            f"IFERROR($O${o_row}/SUM($O$9:$O${8 + len(SEASON_CATEGORIES)})*"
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


def weekly_kill_gain(latest: int, previous: int) -> int:
    """Kill growth between two weeks; 0 without a reading in either week.

    A missing previous week used to count as 0, so the player's whole kill
    total became this week's gain and the maximum everyone is measured by.
    """
    if latest <= 0 or previous <= 0:
        return 0
    return max(latest - previous, 0)


def _load_kills_weekly_gain() -> dict[str, int]:
    """Positive week-over-week kill gain (Event-Teilnahme: Kämpfe/Verteidigung).

    Needs ≥2 KW columns on the Kills sheet. A single post-Fresh-Start column
    means no measurable growth yet → empty dict (kills weight = 0 until Δ exists).
    """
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
        gain = weekly_kill_gain(latest, previous)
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
    if VS_WEEKS_LOCAL.is_file():
        try:
            local = json.loads(VS_WEEKS_LOCAL.read_text(encoding="utf-8"))
            if local.get("vsWeeks"):
                return local
        except (OSError, json.JSONDecodeError) as exc:
            log(f"Local vs_weeks.json unreadable ({exc}), trying Important Links URL")
    request = urllib.request.Request(
        VS_WEEK_CONFIG_URL,
        headers={"User-Agent": "lastwar-tracker"},
    )
    with urllib.request.urlopen(request, timeout=15) as resp:
        return json.loads(resp.read().decode())


def _push_elevated_min(raw_max) -> int | None:
    """Optional push minimum above vs_min_daily (JSON key ``max``, legacy name).

    Ignore empty values and legacy 12M (old Save outlier floor — never a push min).
    """
    if raw_max is None or raw_max == "":
        return None
    parsed = _parse_points(raw_max)
    if parsed is None or parsed <= VS_DAILY_MIN:
        return None
    if parsed == _LEGACY_SAVE_12M:
        return None
    return parsed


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
        entry: dict = {"year": year, "week": week, "mode": mode}
        if mode == "push":
            entry["elevated_min"] = _push_elevated_min(item.get("max"))
        # Save/Economy: weekday mins in code; ignore legacy ``max`` outlier caps.
        out[(year, week)] = entry
    return out


def load_vs_week(for_date: date | None = None) -> dict:
    day = for_date or _vs_sheet_latest_date() or _kpi_game_date()
    iso = day.isocalendar()
    fallback = {
        "year": iso.year,
        "week": iso.week,
        "mode": "push",
        "elevated_min": None,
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
    if found["mode"] == "push":
        eff = found.get("elevated_min") or VS_DAILY_MIN
        log(f"VS week {iso.year}-W{iso.week:02d}: push min={eff}")
    else:
        log(
            f"VS week {iso.year}-W{iso.week:02d}: "
            f"save/economy Mo–Do={VS_SAVE_MIN} Fr–Sa=open"
        )
    return found


def _vs_min_for_day(
    day: date,
    week_mode: str,
    config: dict,
    week_entry: dict | None = None,
) -> int:
    """Per-day VS minimum. Save Fr–Sa return 0 (open: no under / no over)."""
    if day.weekday() == 6:
        return 0
    daily_min = int(config["vs_min_daily"])
    if week_mode == "save":
        if day.weekday() >= 4:
            return 0
        return int(config.get("vs_min_save") or VS_SAVE_MIN)
    elevated = (week_entry or {}).get("elevated_min")
    if elevated and int(elevated) > daily_min:
        return int(elevated)
    return daily_min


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
            week_entry = weeks.get((iso.year, iso.week), {})
            week_mode = week_entry.get("mode", "push")
            min_req = _vs_min_for_day(day, week_mode, config, week_entry)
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
    config = _read_legend_config()
    _names, _row_of, role_by_key = read_members_base()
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
