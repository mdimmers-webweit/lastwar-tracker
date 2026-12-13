#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Regression tests for absence counting in src/analyze/presence.py.

Fixtures mirror real CANONDA readings from Nov 2026 that produced inflated
absence counts: one absence counted once per capture, and implausible values
(e.g. "Vor 8 Std." read as 8 days = 192h).

Run from the project root:  python3 -m unittest discover -s tests -v
"""

import unittest
from datetime import date

from src.analyze.presence import (
    _aggregate_absences,
    _hours_by_member_from_result,
    _iso_week_key,
)

THRESHOLD = 8.0
NAME = "CANONDA"


def _snap(snap_id: str, captured_at: str, hours: float | None, *, seen: bool = True) -> dict:
    """Build a history snapshot with one member reading."""
    game_d = date.fromisoformat(captured_at[:10])
    snap = {
        "id": snap_id,
        "captured_at": captured_at,
        "game_date": game_d.isoformat(),
        "iso_week": _iso_week_key(game_d),
        "sampled": 1,
        "offline": (
            [{"name": NAME, "hours_offline": hours}]
            if hours is not None and hours >= THRESHOLD
            else []
        ),
    }
    if seen:
        snap["seen"] = [] if hours is None else [{"name": NAME, "hours_offline": hours}]
    return snap


def _count(history: dict, iso_week: str) -> int:
    agg = _aggregate_absences(history, iso_week=iso_week, offline_flag_hours=THRESHOLD)
    by_name = {e["name"]: e["count"] for e in agg["per_member"]}
    return by_name.get(NAME, 0)


class AbsenceEpisodeTests(unittest.TestCase):
    def test_same_absence_in_two_captures_counts_once(self):
        # last online ~2026-11-09 21:00, seen offline at 05:31 and 17:06
        history = {"snapshots": [
            _snap("a", "2026-11-10T05:31:00", 9.0),
            _snap("b", "2026-11-10T17:06:00", 20.0),
        ]}
        self.assertEqual(_count(history, "2026-W46"), 1)

    def test_reading_contradicting_earlier_online_evidence_is_rejected(self):
        # 09:06 says online at 03:06; 17:06 "24h" would mean offline since
        # the previous day 17:06 -> impossible, must be dropped
        history = {"snapshots": [
            _snap("a", "2026-11-07T09:06:00", 6.0),
            _snap("b", "2026-11-07T17:06:00", 24.0),
        ]}
        self.assertEqual(_count(history, "2026-W45"), 0)

    def test_day_misread_192h_is_rejected(self):
        # 11h at 05:37 (last online 11-25 18:37) is real; 192h on the next
        # night would mean last online 11-19 -> OCR misread ("Std." vs "Tag")
        history = {"snapshots": [
            _snap("a", "2026-11-26T05:37:00", 11.0),
            _snap("b", "2026-11-27T01:07:00", 192.0),
        ]}
        agg = _aggregate_absences(history, iso_week="2026-W48", offline_flag_hours=THRESHOLD)
        self.assertEqual(_count(history, "2026-W48"), 1)
        self.assertEqual(agg["rejected_readings"], 1)

    def test_two_separate_absences_count_twice(self):
        history = {"snapshots": [
            _snap("a", "2026-11-25T05:31:00", 12.0),  # last online 11-24 17:31
            _snap("b", "2026-11-25T17:00:00", 1.0),   # back online
            _snap("c", "2026-11-26T05:37:00", 11.0),  # last online 11-25 18:37
        ]}
        self.assertEqual(_count(history, "2026-W48"), 2)

    def test_legacy_snapshots_without_seen_still_deduplicate(self):
        history = {"snapshots": [
            _snap("a", "2026-11-10T05:31:00", 9.0, seen=False),
            _snap("b", "2026-11-10T17:06:00", 20.0, seen=False),
        ]}
        self.assertEqual(_count(history, "2026-W46"), 1)

    def test_episode_counted_in_week_of_first_flagged_reading_only(self):
        # Sunday night absence continuing into Monday: count once, in W46
        history = {"snapshots": [
            _snap("a", "2026-11-15T17:06:00", 9.0),   # Sun, W46
            _snap("b", "2026-11-16T05:31:00", 21.0),  # Mon, W47, same absence
        ]}
        self.assertEqual(_count(history, "2026-W46"), 1)
        self.assertEqual(_count(history, "2026-W47"), 0)


class DuplicateRowTests(unittest.TestCase):
    def test_conflicting_duplicate_rows_take_lowest_value(self):
        # Scroll overlap yields the same row twice; one read "2", one "48".
        # The online evidence wins - never flag a member on the higher value.
        raw = {"eintraege": [
            {"name": NAME, "hours_offline": 2.0},
            {"name": NAME, "hours_offline": 48.0},
        ]}
        member_keys = {"canonda": NAME}
        result = _hours_by_member_from_result(raw, {}, member_keys, {"canonda"})
        self.assertEqual(result["canonda"][1], 2.0)


if __name__ == "__main__":
    unittest.main()
