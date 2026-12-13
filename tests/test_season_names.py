#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Season names: junk from rank medals in front of the alliance tag.

Real OCR rows from 2026-12-12; before the fix every one of these players
(ranks 1-4 and more) fell out of the Season tabs.
"""

import unittest

from src.analyze.season_contributions import _match_season_member, _strip_alliance_tag


class StripAllianceTagTests(unittest.TestCase):
    CASES = {
        "Be [DawN] mandarin": "mandarin",
        "x [DawN] Lana 67": "Lana 67",
        "8) [DawN] Heelraiser": "Heelraiser",
        "FQ [Dawn] Heelraiser": "Heelraiser",
        "Kal [DawN]1 damboddan": "damboddan",
        "P| [DawN] Deaths Bro": "Deaths Bro",
        "“ [DawN] Sosiskaa": "Sosiskaa",
        "[DawN] DesertSniper": "DesertSniper",
        "Lana 67": "Lana 67",
        "rePlay": "rePlay",
    }

    def test_prefix_junk_and_tag_removed(self):
        for raw, expected in self.CASES.items():
            with self.subTest(raw=raw):
                self.assertEqual(_strip_alliance_tag(raw), expected)

    def test_brackets_inside_name_kept_when_far_from_start(self):
        # A long name that merely contains brackets later is not cut.
        self.assertEqual(_strip_alliance_tag("VeryLongName [x]"), "VeryLongName [x]")


class TruncatedNameTests(unittest.TestCase):
    MEMBERS = {k: k for k in ("desertsniper", "ajdiebeste", "deathsbrother", "lolop13", "lolop132", "sosiskaa")}

    def test_cut_long_names_match_their_member(self):
        self.assertEqual(_match_season_member("desertsnip", self.MEMBERS), "desertsniper")
        self.assertEqual(_match_season_member("ajdiebest", self.MEMBERS), "ajdiebeste")
        self.assertEqual(_match_season_member("deathsbro", self.MEMBERS), "deathsbrother")

    def test_short_prefix_is_not_guessed(self):
        self.assertIsNone(_match_season_member("lolop1", {"lolop132": "lolop132"}))

    def test_ambiguous_prefix_is_not_guessed(self):
        members = {"deathsbrother": 1, "deathsbrothel": 1}
        self.assertIsNone(_match_season_member("deathsbro", members))


if __name__ == "__main__":
    unittest.main()
