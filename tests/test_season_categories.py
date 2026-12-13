#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Season 5 has three category tabs (Kristallgold, Eroberung, Kills).

Fixtures: the tab row (y 130-260) of real captures from 2026-12-13, without
player names. The old four-tab taps hit Eroberung twice and never verified
which tab was active.
"""

import os
import unittest

from PIL import Image

from src.analyze import season_contributions as analyze
from src.capture import season_contributions as capture

FIXTURES = os.path.join(os.path.dirname(__file__), "fixtures")


def _screen(index: int) -> Image.Image:
    canvas = Image.new("RGB", (1200, 1920), (250, 240, 235))
    with Image.open(os.path.join(FIXTURES, f"season_tabs_{index}.png")) as strip:
        canvas.paste(strip.convert("RGB"), (0, 130))
    return canvas


class ActiveTabTests(unittest.TestCase):
    def test_detects_each_real_tab(self):
        for index in range(3):
            self.assertEqual(capture.active_category_tab(_screen(index)), index)

    def test_blank_screen_is_unclear(self):
        blank = Image.new("RGB", (1200, 1920), (250, 240, 235))
        self.assertIsNone(capture.active_category_tab(blank))


class CategoryLayoutTests(unittest.TestCase):
    def test_three_categories_with_taps_inside_their_tab(self):
        self.assertEqual(len(capture.SEASON_CATEGORIES), 3)
        for cat in capture.SEASON_CATEGORIES:
            low, high = 400 * cat["tab_index"], 400 * (cat["tab_index"] + 1)
            for x, _y in cat["ui_candidates"]:
                self.assertTrue(low < x < high, (cat["key"], x))

    def test_capture_and_analysis_use_the_same_workflows(self):
        cap = [c["manifest_prefix"] for c in capture.SEASON_CATEGORIES]
        ana = [c["workflow"] for c in analyze.SEASON_CATEGORIES]
        self.assertEqual(cap, ana)

    def test_old_crystal_data_still_read(self):
        crystal = analyze.SEASON_CATEGORIES[0]
        self.assertIn("season_support", crystal["legacy_workflows"])

    def test_weights_sum_to_one(self):
        self.assertAlmostEqual(sum(c["weight"] for c in analyze.SEASON_CATEGORIES), 1.0)


if __name__ == "__main__":
    unittest.main()
