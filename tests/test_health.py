#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Tests for src/health.py evaluation (no Sheet access needed)."""

import unittest
from datetime import date

from src.health import Check, evaluate, format_report, missing_members

TODAY = date(2026, 11, 28)
SEASON = Check("Season Defeat", "season_defeat", 2)
VS = Check("VS", "vs_rang", 2, complete_list=False)


def _result(day: str, n: int = 3) -> dict:
    return {"datum": day, "eintraege": [{"name": f"p{i}"} for i in range(n)]}


class EvaluateTests(unittest.TestCase):
    def test_stale_season_is_a_problem(self):
        # the 6-week silent gap: last season data 2026-08-18
        f = evaluate(SEASON, _result("2026-08-18"), TODAY, [], set())
        self.assertTrue(f.problems)
        self.assertIn("2026-08-18", f.problems[0])

    def test_no_data_at_all_is_a_problem(self):
        self.assertEqual(evaluate(SEASON, None, TODAY, [], set()).problems, ["keine Daten vorhanden"])

    def test_fresh_and_complete_is_ok(self):
        f = evaluate(SEASON, _result("2026-11-28"), TODAY, [], set())
        self.assertEqual((f.problems, f.infos), ([], []))

    def test_missing_member_in_complete_list_is_a_problem(self):
        f = evaluate(SEASON, _result("2026-11-28"), TODAY, ["Clөu"], set())
        self.assertIn("Clөu", f.problems[0])

    def test_missing_member_in_vs_is_info_only(self):
        # VS hides players with 0 points
        f = evaluate(VS, _result("2026-11-27"), TODAY, ["CANONDA"], set())
        self.assertEqual(f.problems, [])
        self.assertIn("CANONDA", f.infos[0])

    def test_exempt_member_is_ignored(self):
        f = evaluate(SEASON, _result("2026-11-28"), TODAY, ["Lana 67"], {"lana67"})
        self.assertEqual(f.problems, [])

    def test_empty_capture_is_a_problem(self):
        f = evaluate(SEASON, _result("2026-11-28", n=0), TODAY, [], set())
        self.assertIn("ohne Einträge", f.problems[0])


class MissingMembersTests(unittest.TestCase):
    def test_matched_members_are_not_missing(self):
        member_keys = {"canonda": "CANONDA", "fe10": "Fé10"}
        entries = [{"name": "CANONDA"}, {"name": "Fe10"}]
        self.assertEqual(missing_members(entries, member_keys, {"canonda", "fe10"}, {}), [])

    def test_unmatched_member_is_reported(self):
        member_keys = {"canonda": "CANONDA", "fe10": "Fé10"}
        self.assertEqual(missing_members([{"name": "CANONDA"}], member_keys, {"canonda", "fe10"}, {}),
                         ["Fé10"])


class ReportTests(unittest.TestCase):
    def test_report_not_ok_when_any_problem(self):
        ok, text = format_report([
            evaluate(SEASON, _result("2026-08-18"), TODAY, [], set()),
            evaluate(VS, _result("2026-11-27"), TODAY, [], set()),
        ])
        self.assertFalse(ok)
        self.assertIn("✗ Season Defeat", text)
        self.assertIn("✓ VS", text)


if __name__ == "__main__":
    unittest.main()
