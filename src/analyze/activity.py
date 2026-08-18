#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""src/analyze/activity.py — Aktivitäts-KPI aus VS, Saison, Kills und Spende."""

from datetime import date

from src.analyze.base import get_or_create_worksheet, name_key

LEADERSHIP_ROLES = {"R4", "R5"}

KPI_WEIGHT_KILLS = 0.15
KPI_WEIGHT_DONATIONS = 0.20
KPI_WEIGHT_SEASON = 0.35
KPI_WEIGHT_VS = 0.30

VS_DAILY_TARGET = 7_200_000

SEASON_SHEETS = {
    "Saison - Unterstützung": 0.20,
    "Saison - Aufräumen": 0.20,
    "Saison - Eroberung": 0.30,
    "Saison - Eliminierung": 0.30,
}


def _digits_int(val) -> int:
    return int("".join(c for c in str(val) if c.isdigit()) or 0)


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


def _load_vs_week_scores() -> dict[str, float]:
    ws = get_or_create_worksheet("VS")
    values = ws.get_all_values()
    if len(values) < 2:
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
            if col_idx >= len(row):
                continue
            points = _digits_int(row[col_idx])
            day_scores.append(
                min(points / VS_DAILY_TARGET, 1.0) if VS_DAILY_TARGET > 0 else 0.0
            )
        if day_scores:
            scores[key] = day_scores
    return {key: sum(vals) / len(vals) for key, vals in scores.items()}


def _season_score(player_key: str,
                  latest_by_sheet: dict[str, dict[str, int]],
                  max_by_sheet: dict[str, int]) -> float:
    score = 0.0
    for tab, weight in SEASON_SHEETS.items():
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
    role_by_key = _role_by_key(dashboard_rows)
    season_latest, season_max = load_season_latest()
    kills, kills_max = _relative_to_max(_load_kills_weekly_gain())
    donations, donations_max = _relative_to_max(_load_named_latest("Donations", 1))
    vs_scores = _load_vs_week_scores()
    return {
        "role_by_key": role_by_key,
        "season_latest": season_latest,
        "season_max": season_max,
        "kills": kills,
        "kills_max": kills_max,
        "donations": donations,
        "donations_max": donations_max,
        "vs_scores": vs_scores,
    }


def season_activity(role: str, name: str, inputs: dict) -> float:
    return _season_score(
        name_key(name),
        inputs["season_latest"],
        inputs["season_max"],
    )


def activity_kpi(role: str, name: str, inputs: dict) -> float:
    player_key = name_key(name)
    season = _season_score(player_key, inputs["season_latest"], inputs["season_max"])
    kills = _ratio(inputs["kills"].get(player_key, 0), inputs["kills_max"])
    donations = _ratio(inputs["donations"].get(player_key, 0), inputs["donations_max"])
    vs = inputs["vs_scores"].get(player_key, 0.0)
    score = (
        KPI_WEIGHT_KILLS * kills
        + KPI_WEIGHT_DONATIONS * donations
        + KPI_WEIGHT_SEASON * season
        + KPI_WEIGHT_VS * vs
    )
    if role in LEADERSHIP_ROLES:
        score = min(score * 1.30, 1.0)
    return score
