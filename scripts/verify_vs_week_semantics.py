#!/usr/bin/env python3
"""Sanity checks for VS week push/save semantics (7.2M fixed Save)."""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.analyze.activity import (  # noqa: E402
    VS_DAILY_MIN,
    VS_OUTLIER_MAX,
    VS_SAVE_MIN,
    _push_elevated_min,
    vs_weeks_index,
)


def assert_eq(label: str, got, want) -> None:
    if got != want:
        raise AssertionError(f"{label}: got {got!r}, want {want!r}")


def main() -> int:
    assert_eq("daily min", VS_DAILY_MIN, 7_200_000)
    assert_eq("save min == daily", VS_SAVE_MIN, VS_DAILY_MIN)
    assert_eq("push empty elevated", _push_elevated_min(None), None)
    assert_eq("push legacy 12M ignored", _push_elevated_min(12_000_000), None)
    assert_eq("push elevated 9M", _push_elevated_min(9_000_000), 9_000_000)

    idx = vs_weeks_index(
        {
            "vsWeeks": [
                {"year": 2026, "week": 43, "mode": "push", "max": 9_000_000},
                {"year": 2026, "week": 44, "mode": "push", "max": VS_OUTLIER_MAX},
                {"year": 2026, "week": 45, "mode": "save", "max": 12_000_000},
            ]
        }
    )
    assert_eq("push elevated entry", idx[(2026, 43)].get("elevated_min"), 9_000_000)
    assert_eq("push 12M ignored", idx[(2026, 44)].get("elevated_min"), None)
    assert_eq("save has no outlier", "outlier_max" not in idx[(2026, 45)], True)
    assert_eq("save mode", idx[(2026, 45)]["mode"], "save")
    print(
        f"OK constants daily={VS_DAILY_MIN} save={VS_SAVE_MIN} "
        f"(legacy ignore={VS_OUTLIER_MAX})"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
