#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Daily donations must be captured before the reset (daily list restarts at 0)."""

import unittest
from datetime import datetime
from pathlib import Path

from src.capture.base import BERLIN_TZ, game_date_at, in_prereset_window

ROOT = Path(__file__).resolve().parent.parent


def _at(month: int, day: int, hour: int, minute: int) -> datetime:
    return datetime(2026, month, day, hour, minute, tzinfo=BERLIN_TZ)


class PreResetWindowTests(unittest.TestCase):
    def test_winter_runs_only_at_0230(self):
        self.assertTrue(in_prereset_window(_at(12, 29, 2, 30), 30, 7))
        self.assertFalse(in_prereset_window(_at(12, 29, 3, 30), 30, 7))
        self.assertFalse(in_prereset_window(_at(12, 29, 5, 0), 30, 7))

    def test_summer_runs_only_at_0330(self):
        self.assertFalse(in_prereset_window(_at(7, 7, 2, 30), 30, 7))
        self.assertTrue(in_prereset_window(_at(7, 7, 3, 30), 30, 7))

    def test_capture_belongs_to_the_day_that_is_ending(self):
        self.assertEqual(game_date_at(_at(12, 29, 2, 30)).isoformat(), "2026-12-28")


class ScheduleTests(unittest.TestCase):
    def test_morning_pipeline_does_not_capture_donations(self):
        text = (ROOT / "scripts/cron_morning_pipeline.sh").read_text(encoding="utf-8")
        self.assertNotIn("run_cap donations", text)

    def test_every_day_has_a_prereset_run(self):
        text = (ROOT / "scripts/crontab").read_text(encoding="utf-8")
        self.assertRegex(text, r"(?m)^30 2,3 \* \* 1-6 .*cron_daily_prereset\.sh")
        self.assertRegex(text, r"(?m)^30 2,3 \* \* 0 .*cron_sunday_prereset\.sh")


if __name__ == "__main__":
    unittest.main()
