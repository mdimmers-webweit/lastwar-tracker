#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""List-end detection for bouncing lists (season ranking, 2026-11-28).

Distances measured on the real Clean Up capture: neighbour distance stays
high at the list end because the list bounces between two states, while
the distance to the screen two steps back drops to ~0.
"""

import unittest

from src.capture.base import is_stalled

# hamming(i, i-1) and hamming(i, i-2) for screens 2.. of the Clean Up run
D1 = [48, 35, 48, 56, 37, 26, 49, 30, 25, 43, 44, 39, 15, 61, 65, 55, 35, 59, 44, 42,
      32, 28, 62, 53, 0, 71, 71, 65, 65, 69, 69, 62, 62, 68, 68, 71, 71]
D2 = [33, 51, 43, 36, 47, 35, 37, 39, 35, 44, 23, 53, 32, 60, 54, 64, 58, 52, 39, 18,
      28, 52, 52, 67, 53, 71, 0, 10, 0, 10, 0, 7, 0, 8, 0, 15, 0]


def _end_index(bounce_threshold, stall_limit=3, progress_threshold=10):
    stalls = 0
    for i, (d1, d2) in enumerate(zip(D1, D2)):
        stalls = stalls + 1 if is_stalled(d1, d2, progress_threshold, bounce_threshold) else 0
        if stalls >= stall_limit:
            return i
    return None


class ListEndTests(unittest.TestCase):
    def test_old_logic_never_detects_bouncing_end(self):
        self.assertIsNone(_end_index(bounce_threshold=None))

    def test_bounce_check_stops_shortly_after_real_end(self):
        end = _end_index(bounce_threshold=16)
        self.assertIsNotNone(end)
        self.assertGreaterEqual(end, 26)   # real end reached around here
        self.assertLessEqual(end, 30)

    def test_no_false_end_before_list_end(self):
        # minimum i-2 distance before the end was 18
        self.assertFalse(is_stalled(40, 18, 10, 16))


if __name__ == "__main__":
    unittest.main()
