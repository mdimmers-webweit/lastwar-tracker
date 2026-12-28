#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Daily value check, unique result files, rank-1 detection (Dec 2026 bugs)."""

import unittest

from PIL import Image

from src.analyze.base import result_path_for
from src.analyze.kills import pick_monotonic
from src.capture.season_contributions import RANK2_BLUE, rank1_visible
from src.health import implausible_values


class ImplausibleValuesTests(unittest.TestCase):
    def test_lost_digit_is_reported(self):
        got = implausible_values({"mandarin": [3537496]}, {"mandarin": [29191295]})
        self.assertEqual(len(got), 1)
        self.assertIn("gesunken", got[0])

    def test_digit_gained_again_is_reported(self):
        self.assertIn("Sprung", implausible_values({"m": [29191295]}, {"m": [2929445]})[0])

    def test_contradicting_readings_are_reported(self):
        got = implausible_values({"Everton": [627610, 123456627610]}, {"Everton": [627610]})
        self.assertIn("widersprüchlich", got[0])

    def test_normal_growth_and_new_member_are_fine(self):
        self.assertEqual(implausible_values({"a": [35374969], "new": [500]}, {"a": [29912957]}), [])

    def test_small_values_may_jump(self):
        self.assertEqual(implausible_values({"a": [90000]}, {"a": [1000]}), [])


class TruncatedReadingTests(unittest.TestCase):
    def test_cut_reading_does_not_win_on_latest_day(self):
        # Banu89 2026-12-26: one of two screens lost the last digit
        got = pick_monotonic({"2026-12-19": [11616870], "2026-12-26": [1242980, 12429808]})
        self.assertEqual(got, {"2026-12-19": 11616870, "2026-12-26": 12429808})

    def test_resolved_or_tiny_differences_are_not_reported(self):
        self.assertEqual(implausible_values({"Banu89": [1242980, 12429808]}, {}), [])
        self.assertEqual(implausible_values({"Andre": [299090, 299690]}, {}), [])


class ResultPathTests(unittest.TestCase):
    def test_same_second_on_two_days_gives_two_files(self):
        a = result_path_for("/x/captures/20261220/staerke_kills_023639.json")
        b = result_path_for("/x/captures/20261227/staerke_kills_023639.json")
        self.assertNotEqual(a, b)
        self.assertTrue(a.endswith("staerke_kills_023639_20261220.result.json"))


class SeasonReadingsTests(unittest.TestCase):
    def test_name_digits_do_not_win(self):
        got = pick_monotonic({"2026-12-25": [627610], "2026-12-26": [627610, 123456627610]})
        self.assertEqual(got["2026-12-26"], 627610)


class Rank1VisibleTests(unittest.TestCase):
    @staticmethod
    def _screen(blue_from: int) -> Image.Image:
        img = Image.new("RGB", (1200, 1920), (253, 245, 245))
        img.paste(RANK2_BLUE, (100, blue_from, 1095, blue_from + 170))
        return img

    def test_rank1_hidden(self):
        for y in (424, 452, 468):
            self.assertFalse(rank1_visible(self._screen(y)))

    def test_rank1_visible(self):
        self.assertTrue(rank1_visible(self._screen(612)))


if __name__ == "__main__":
    unittest.main()
