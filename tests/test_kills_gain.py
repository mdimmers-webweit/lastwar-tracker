#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Weekly kill gain: no gain without a reading in the previous week."""

import unittest

from src.analyze.activity import weekly_kill_gain


class WeeklyKillGainTests(unittest.TestCase):
    def test_missing_previous_week_is_no_gain(self):
        # Heelraiser, 2026-KW50 missing: the whole total counted as gain
        self.assertEqual(weekly_kill_gain(9925898, 0), 0)

    def test_growth(self):
        self.assertEqual(weekly_kill_gain(17815912, 16609833), 1206079)

    def test_shrinking_or_missing_latest_is_no_gain(self):
        self.assertEqual(weekly_kill_gain(100, 150), 0)
        self.assertEqual(weekly_kill_gain(0, 150), 0)


if __name__ == "__main__":
    unittest.main()
