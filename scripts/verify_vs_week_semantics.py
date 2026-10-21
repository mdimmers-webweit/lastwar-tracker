#!/usr/bin/env python3
"""Sanity checks for VS week push/save (Economy) semantics."""

from __future__ import annotations

import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.analyze.activity import (  # noqa: E402
    VS_DAILY_MIN,
    VS_SAVE_MIN,
    _push_elevated_min,
    _vs_min_for_day,
    vs_weeks_index,
)


def assert_eq(label: str, got, want) -> None:
    if got != want:
        raise AssertionError(f"{label}: got {got!r}, want {want!r}")


def main() -> int:
    assert_eq("daily min", VS_DAILY_MIN, 7_200_000)
    assert_eq("save Mo–Do min", VS_SAVE_MIN, 7_200_000)
    assert_eq("push empty elevated", _push_elevated_min(None), None)
    assert_eq("push legacy 12M ignored", _push_elevated_min(12_000_000), None)
    assert_eq("push elevated 9M", _push_elevated_min(9_000_000), 9_000_000)

    idx = vs_weeks_index(
        {
            "vsWeeks": [
                {"year": 2026, "week": 43, "mode": "push", "max": 9_000_000},
                {"year": 2026, "week": 44, "mode": "push", "max": 12_000_000},
                {"year": 2026, "week": 45, "mode": "save", "max": 12_000_000},
                {"year": 2026, "week": 46, "mode": "save", "max": 72_000_000},
            ]
        }
    )
    assert_eq("push elevated entry", idx[(2026, 43)].get("elevated_min"), 9_000_000)
    assert_eq("push 12M ignored", idx[(2026, 44)].get("elevated_min"), None)
    assert_eq("save has no outlier", "outlier_max" not in idx[(2026, 45)], True)
    assert_eq("save ignores extreme max", "outlier_max" not in idx[(2026, 46)], True)
    assert_eq("save has no elevated", "elevated_min" not in idx[(2026, 45)], True)
    assert_eq("save mode", idx[(2026, 45)]["mode"], "save")

    legend = {
        "vs_min_daily": VS_DAILY_MIN,
        "vs_min_save": VS_SAVE_MIN,
    }
    # 2026-10-19 = Monday, 20=Tue, 23=Fri, 24=Sat
    mon = date(2026, 10, 19)
    tue = date(2026, 10, 20)
    fri = date(2026, 10, 23)
    sat = date(2026, 10, 24)
    assert_eq("save Mo min", _vs_min_for_day(mon, "save", legend), VS_SAVE_MIN)
    assert_eq("save Di min", _vs_min_for_day(tue, "save", legend), VS_SAVE_MIN)
    assert_eq("save Fr open", _vs_min_for_day(fri, "save", legend), 0)
    assert_eq("save Sa open", _vs_min_for_day(sat, "save", legend), 0)
    assert_eq("push Fr min", _vs_min_for_day(fri, "push", legend), VS_DAILY_MIN)
    # 10M on Tue save: above Mo–Do min → OK (not over — no cap)
    assert_eq("10M above Di min", 10_000_000 > _vs_min_for_day(tue, "save", legend), True)
    # 8M on Mon above 7.2M → OK
    assert_eq("8M Mo OK", 8_000_000 > _vs_min_for_day(mon, "save", legend), True)
    # Under Mo 7.2M
    assert_eq("under Mo", 7_000_000 < _vs_min_for_day(mon, "save", legend), True)

    print(
        f"OK constants Mo–Do={VS_SAVE_MIN} "
        f"push={VS_DAILY_MIN}; Fr–Sa save open"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
