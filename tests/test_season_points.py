#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Season points: cut digits and name digits (real readings, 2026-12-26)."""

import unittest

from src.analyze.local_ocr import parse_grouped_points


class ParseGroupedPointsTests(unittest.TestCase):
    def test_intact_values(self):
        for text, want in {"35.374.969": "35374969", "983.352": "983352", "979": "979"}.items():
            with self.subTest(text=text):
                self.assertEqual(parse_grouped_points(text), want)

    def test_lost_last_digit_is_rejected(self):
        for text in ("35.374.96", "31.096.46", "22.786.68"):
            with self.subTest(text=text):
                self.assertEqual(parse_grouped_points(text), "")

    def test_name_digits_in_front_are_dropped(self):
        self.assertEqual(parse_grouped_points("3 825.111"), "825111")
        self.assertEqual(parse_grouped_points("123456 627.610"), "627610")

    def test_glued_name_digits_are_rejected(self):
        self.assertEqual(parse_grouped_points("123456627.610"), "")

    def test_empty(self):
        self.assertEqual(parse_grouped_points(""), "")


if __name__ == "__main__":
    unittest.main()
