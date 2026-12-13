#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Tests: members hidden by the game count as "offline at least X h".

The in-game member list is sorted by last-online and shows only ~66 of 85 R3
members (captures 2026-11-28); the longest-offline ones are missing.
"""

import unittest
from datetime import date

from src.analyze.presence import _aggregate_absences, _iso_week_key, infer_missing

THRESHOLD = 8.0


def _snap(snap_id: str, captured_at: str, rows: list[dict]) -> dict:
    d = date.fromisoformat(captured_at[:10])
    return {"id": snap_id, "captured_at": captured_at, "game_date": d.isoformat(),
            "iso_week": _iso_week_key(d), "seen": rows}


def _member(agg: dict, name: str) -> dict:
    return next((e for e in agg["per_member"] if e["name"] == name), {})


class InferMissingTests(unittest.TestCase):
    SEEN = [{"name": "A", "hours_offline": 0.0},
            {"name": "B", "hours_offline": 11.0},
            {"name": "C", "hours_offline": 17.0},
            {"name": "D", "hours_offline": 192.0}]  # one inflated misread
    EXPECTED = {"a": "A", "buckioio": "Buckioio", "tomatofake": "Tomatofake"}

    def test_missing_members_get_second_highest_visible_value(self):
        got = infer_missing(self.SEEN, self.EXPECTED, list_complete=True)
        self.assertEqual([e["name"] for e in got], ["Buckioio", "Tomatofake"])
        self.assertTrue(all(e["hours_offline"] == 17.0 and e["inferred"] for e in got))

    def test_no_inference_without_complete_list(self):
        self.assertEqual(infer_missing(self.SEEN, self.EXPECTED, list_complete=False), [])


class InferredEpisodeTests(unittest.TestCase):
    def test_consecutive_lower_bounds_are_one_absence(self):
        history = {"snapshots": [
            _snap("a", "2026-11-28T05:30:00", [{"name": "Buckioio", "hours_offline": 17.0, "inferred": True}]),
            _snap("b", "2026-11-28T17:00:00", [{"name": "Buckioio", "hours_offline": 22.0, "inferred": True}]),
            _snap("c", "2026-11-29T05:30:00", [{"name": "Buckioio", "hours_offline": 15.0, "inferred": True}]),
        ]}
        agg = _aggregate_absences(history, iso_week="2026-W48", offline_flag_hours=THRESHOLD)
        m = _member(agg, "Buckioio")
        self.assertEqual(m["count"], 1)
        self.assertEqual(m["max_hours"], 22.0)
        self.assertTrue(m["max_hours_lower_bound"])

    def test_online_in_between_splits_absences(self):
        history = {"snapshots": [
            _snap("a", "2026-11-28T05:30:00", [{"name": "X", "hours_offline": 17.0, "inferred": True}]),
            _snap("b", "2026-11-28T17:00:00", [{"name": "X", "hours_offline": 0.0}]),
            _snap("c", "2026-11-29T05:30:00", [{"name": "X", "hours_offline": 15.0, "inferred": True}]),
        ]}
        agg = _aggregate_absences(history, iso_week="2026-W48", offline_flag_hours=THRESHOLD)
        self.assertEqual(_member(agg, "X")["count"], 2)

    def test_exact_value_replaces_bound_when_higher(self):
        history = {"snapshots": [
            _snap("a", "2026-11-28T05:30:00", [{"name": "X", "hours_offline": 17.0, "inferred": True}]),
            _snap("b", "2026-11-28T17:00:00", [{"name": "X", "hours_offline": 40.0}]),
        ]}
        m = _member(_aggregate_absences(history, iso_week="2026-W48", offline_flag_hours=THRESHOLD), "X")
        self.assertEqual((m["count"], m["max_hours"], m["max_hours_lower_bound"]), (1, 40.0, False))

    def test_lower_bound_does_not_reject_later_exact_value(self):
        # bound says last online <= 11-27 12:30; exact 40h says 11-27 01:00.
        # Both fit - the exact value must not be dropped as implausible.
        history = {"snapshots": [
            _snap("a", "2026-11-28T05:30:00", [{"name": "X", "hours_offline": 17.0, "inferred": True}]),
            _snap("b", "2026-11-28T17:00:00", [{"name": "X", "hours_offline": 40.0}]),
        ]}
        agg = _aggregate_absences(history, iso_week="2026-W48", offline_flag_hours=THRESHOLD)
        self.assertEqual(agg["rejected_readings"], 0)


if __name__ == "__main__":
    unittest.main()
