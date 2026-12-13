#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Regression tests for kills.pick_monotonic (real readings, Oct/Nov 2026)."""

import unittest

from src.analyze.kills import pick_monotonic


class PickMonotonicTests(unittest.TestCase):
    def test_foreign_row_misread_as_name_is_dropped(self):
        # 10-22: "IamJazzyy" row actually carried JazzHandsThomas' 1,620,940
        per_day = {
            "2026-10-22": [1620940, 1289481],
            "2026-10-23": [1289481],
            "2026-11-26": [1290028],
        }
        got = pick_monotonic(per_day)
        self.assertEqual(got["2026-10-22"], 1289481)
        self.assertGreaterEqual(got["2026-11-26"] - got["2026-10-22"], 0)

    def test_digit_misread_upwards_is_dropped(self):
        # 1820978 is 1620978 with a 6 read as 8
        per_day = {
            "2026-10-22": [1620978, 1820978],
            "2026-10-23": [1620978],
            "2026-11-26": [1795546],
        }
        self.assertEqual(pick_monotonic(per_day)["2026-10-22"], 1620978)

    def test_single_readings_are_kept(self):
        per_day = {"2026-10-22": [100], "2026-10-29": [150]}
        self.assertEqual(pick_monotonic(per_day), {"2026-10-22": 100, "2026-10-29": 150})

    def test_unchanged_total_stays_flat(self):
        per_day = {d: [1161580] for d in ("2026-10-22", "2026-11-07", "2026-11-26")}
        self.assertEqual(set(pick_monotonic(per_day).values()), {1161580})


if __name__ == "__main__":
    unittest.main()
