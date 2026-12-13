#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Tablet discovery after IP change (Fire OS randomises its WLAN MAC, 2026-12-01)."""

import unittest

from src.capture.base import TABLET_MODEL, find_tablet_endpoint, parse_mdns_endpoints

MDNS_OUT = """List of discovered mdns services
adb-G0W1abc-xyz\t_adb-tls-connect._tcp\t192.168.178.151:41237
adb-G0W1abc-xyz\t_adb-tls-pairing._tcp\t192.168.178.151:38211
"""


class TabletDiscoveryTests(unittest.TestCase):
    def test_parse_mdns_endpoints(self):
        self.assertEqual(
            parse_mdns_endpoints(MDNS_OUT),
            ["192.168.178.151:41237", "192.168.178.151:38211"],
        )

    def test_parse_mdns_empty(self):
        self.assertEqual(parse_mdns_endpoints("List of discovered mdns services\n"), [])

    def test_picks_tablet_and_skips_other_devices(self):
        models = {"192.168.178.20:5555": "AFTMM", "192.168.178.151:5555": TABLET_MODEL}
        found = find_tablet_endpoint(list(models), lambda e: models[e])
        self.assertEqual(found, "192.168.178.151:5555")

    def test_none_when_tablet_absent(self):
        self.assertIsNone(find_tablet_endpoint(["192.168.178.20:5555"], lambda e: ""))


if __name__ == "__main__":
    unittest.main()
