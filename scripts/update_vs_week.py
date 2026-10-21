#!/usr/bin/env python3
"""Persist VS week mode (push/save) for Analyze — dawn-dashboard/data/vs_weeks.json."""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
VS_WEEKS_PATH = ROOT / "dawn-dashboard" / "data" / "vs_weeks.json"
BERLIN = ZoneInfo("Europe/Berlin")
def _game_date() -> datetime.date:
    now = datetime.now(BERLIN)
    reset = 4 if now.dst() else 3
    if now.hour < reset:
        return (now - timedelta(days=1)).date()
    return now.date()


def _load_weeks() -> list[dict]:
    if not VS_WEEKS_PATH.is_file():
        return []
    data = json.loads(VS_WEEKS_PATH.read_text(encoding="utf-8"))
    items = data.get("vsWeeks")
    return list(items) if isinstance(items, list) else []


def _save_weeks(weeks: list[dict]) -> None:
    VS_WEEKS_PATH.parent.mkdir(parents=True, exist_ok=True)
    VS_WEEKS_PATH.write_text(
        json.dumps({"vsWeeks": weeks}, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


def _normalize_existing(item: dict) -> dict:
    y, w = int(item["year"]), int(item["week"])
    mode = str(item.get("mode") or "push").lower()
    out: dict = {"year": y, "week": w, "mode": mode}
    if "max" in item and item.get("max") not in (None, ""):
        out["max"] = int(item["max"])
    if isinstance(item.get("champion"), dict):
        out["champion"] = dict(item["champion"])
    return out


def _upsert(weeks: list[dict], entry: dict) -> list[dict]:
    year, week = int(entry["year"]), int(entry["week"])
    out: list[dict] = []
    replaced = False
    for item in weeks:
        try:
            y, w = int(item["year"]), int(item["week"])
        except (KeyError, TypeError, ValueError):
            continue
        if (y, w) == (year, week):
            merged = dict(entry)
            # Keep existing champion unless the new entry sets one.
            if "champion" not in merged and isinstance(item.get("champion"), dict):
                merged["champion"] = dict(item["champion"])
            out.append(merged)
            replaced = True
        else:
            out.append(_normalize_existing(item))
    if not replaced:
        out.append(dict(entry))
    out.sort(key=lambda x: (int(x["year"]), int(x["week"])))
    return out


def main() -> int:
    parser = argparse.ArgumentParser(description="Update VS week push/save in vs_weeks.json")
    parser.add_argument("--mode", choices=("push", "save"), required=False)
    parser.add_argument(
        "--max",
        type=int,
        default=None,
        help="Push only: optional elevated min (>7.2M). Save ignores --max (Mo–Do 7.2M / Fr–Sa open).",
    )
    parser.add_argument("--year", type=int, default=None)
    parser.add_argument("--week", type=int, default=None, help="ISO week number")
    parser.add_argument("--list", action="store_true", help="Print current vsWeeks and exit")
    args = parser.parse_args()

    if args.list:
        print(json.dumps({"vsWeeks": _load_weeks()}, ensure_ascii=False, indent=2))
        return 0

    if not args.mode:
        parser.error("--mode is required unless using --list")

    day = _game_date()
    iso = day.isocalendar()
    year = args.year if args.year is not None else iso.year
    week = args.week if args.week is not None else iso.week
    if args.mode == "save" and args.max is not None:
        print("Save ignores --max (Mo–Do 7.2M / Fr–Sa open)", file=sys.stderr)
    max_points = args.max if args.max is not None else 0
    if args.mode == "push" and max_points and max_points <= 7_200_000:
        print("Push --max must be above 7.2M or omitted", file=sys.stderr)
        return 1

    entry = {"year": year, "week": week, "mode": args.mode}
    if args.mode == "push" and max_points > 7_200_000:
        entry["max"] = max_points
    weeks = _upsert(_load_weeks(), entry)
    _save_weeks(weeks)
    max_note = entry.get("max", "—")
    print(
        f"Wrote {VS_WEEKS_PATH.relative_to(ROOT)}: "
        f"{year}-W{week:02d} mode={args.mode} max={max_note}"
    )
    print("Re-run export for dashboard meta: python3 scripts/export_dashboard_json.py")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
