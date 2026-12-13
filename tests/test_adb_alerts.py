#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""ADB alerts: WLAN-only warning once a day, clear message when the port is closed."""

import importlib.util
import os
import unittest

_PATH = os.path.join(os.path.dirname(__file__), "..", "scripts", "adb_ensure.py")
_spec = importlib.util.spec_from_file_location("adb_ensure", _PATH)
adb_ensure = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(adb_ensure)


class WifiOnlyWarningTests(unittest.TestCase):
    def test_warns_when_only_wlan(self):
        status = {"ok": True, "usb": False, "tcp5555": True}
        self.assertTrue(adb_ensure.wifi_only_warning_due(status, "2026-12-13", ""))

    def test_once_per_day(self):
        status = {"ok": True, "usb": False, "tcp5555": True}
        self.assertFalse(adb_ensure.wifi_only_warning_due(status, "2026-12-13", "2026-12-13"))
        self.assertTrue(adb_ensure.wifi_only_warning_due(status, "2026-12-14", "2026-12-13"))

    def test_no_warning_with_usb_or_when_offline(self):
        self.assertFalse(adb_ensure.wifi_only_warning_due({"ok": True, "usb": True}, "d", ""))
        self.assertFalse(adb_ensure.wifi_only_warning_due({"ok": False, "usb": False}, "d", ""))


class FailSubjectTests(unittest.TestCase):
    def test_reachable_tablet_means_port_closed(self):
        self.assertIn("ADB-Port zu", adb_ensure.fail_subject(True))

    def test_unreachable_tablet_keeps_old_subject(self):
        self.assertEqual(adb_ensure.fail_subject(False), "ADB offline – Tablet/WLAN prüfen")


if __name__ == "__main__":
    unittest.main()
