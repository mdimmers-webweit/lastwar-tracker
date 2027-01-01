#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Agreed capture schedule: only the Saturday game day is captured before the reset."""

import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


class ScheduleTests(unittest.TestCase):
    def setUp(self):
        text = (ROOT / "scripts/crontab").read_text(encoding="utf-8")
        self.jobs = [l for l in text.splitlines() if l.strip() and not l.startswith("#")]

    def test_only_one_prereset_run_in_the_night_saturday_to_sunday(self):
        jobs = [j for j in self.jobs if "prereset" in j]
        self.assertEqual(len(jobs), 1)
        self.assertTrue(jobs[0].startswith("30 2,3 * * 0 "))
        self.assertIn("cron_sunday_prereset.sh", jobs[0])

    def test_weekday_captures_run_after_the_reset(self):
        jobs = [j for j in self.jobs if "cron_morning_pipeline.sh" in j]
        self.assertEqual(len(jobs), 1)
        self.assertTrue(jobs[0].startswith("0 5 * * 2-6 "))
        text = (ROOT / "scripts/cron_morning_pipeline.sh").read_text(encoding="utf-8")
        self.assertIn("run_cap donations", text)


if __name__ == "__main__":
    unittest.main()
