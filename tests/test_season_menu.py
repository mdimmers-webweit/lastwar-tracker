#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Regression tests for locating the season tile in the alliance menu.

Before the fix, a German UI ("Saisonbeiträge") was misread as offseason and
the hard-coded tap hit "Allianzstadt". Fixture: real capture from 2026-11-28.

Run from the project root:  python3 -m unittest discover -s tests -v
"""

import os
import tempfile
import unittest

from PIL import Image, ImageDraw

from src.capture.season_contributions import find_season_tile

FIXTURE = os.path.join(os.path.dirname(__file__), "fixtures", "alliance_menu_de_season.png")
LEFT_COLUMN = (110, 590)


class SeasonTileTests(unittest.TestCase):
    def test_finds_german_season_tile_in_left_column(self):
        tile = find_season_tile(FIXTURE)
        self.assertIsNotNone(tile)
        x, y = tile
        self.assertTrue(LEFT_COLUMN[0] < x < LEFT_COLUMN[1], x)
        self.assertTrue(1480 < y < 1620, y)

    def test_menu_without_season_tile_returns_none(self):
        # Simulate offseason: paint the season tile in the blue of normal tiles.
        with Image.open(FIXTURE) as img:
            img = img.convert("RGB")
            ImageDraw.Draw(img).rectangle((110, 1478, 590, 1625), fill=(161, 172, 202))
            with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as fh:
                img.save(fh.name)
                path = fh.name
        try:
            self.assertIsNone(find_season_tile(path))
        finally:
            os.unlink(path)


if __name__ == "__main__":
    unittest.main()
