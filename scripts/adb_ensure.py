#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""ADB sicherstellen + Healthcheck + Tablet wachhalten.

Aufruf:
  python3 scripts/adb_ensure.py              # verbinden, Exit 0/1
  python3 scripts/adb_ensure.py --check      # Healthcheck + Mail bei Fail
  python3 scripts/adb_ensure.py --keep-awake # nur Wachhalten (Cron alle 2 Min)
  python3 scripts/adb_ensure.py --usb-event  # von udev aufgerufen
"""

from __future__ import annotations

import argparse
import sys
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.capture.base import (  # noqa: E402
    TABLET_IP,
    adb_healthcheck,
    adb_verbinden,
    harden_tablet_network,
    keep_tablet_awake,
    log,
)
from src.notify import send_alert  # noqa: E402


def main() -> int:
    p = argparse.ArgumentParser(description="Last War ADB ensure/healthcheck")
    p.add_argument("--check", action="store_true",
                   help="Healthcheck; bei Fail Mail (Cooldown)")
    p.add_argument("--keep-awake", action="store_true",
                   help="Wachhalten (fake-plug + stayon); still bei OK")
    p.add_argument("--usb-event", action="store_true",
                   help="USB eingesteckt: kurz warten, dann verbinden")
    p.add_argument("--quiet-ok", action="store_true",
                   help="Bei Erfolg nichts mailen (Standard)")
    args = p.parse_args()

    if args.usb_event:
        time.sleep(3)

    if args.keep_awake:
        if keep_tablet_awake():
            log("ADB keep-awake OK")
            return 0
        log("ADB keep-awake FAIL: keine Verbindung")
        send_alert(
            "ADB offline – Tablet/WLAN prüfen",
            (
                f"Zeit: {datetime.now().isoformat(timespec='seconds')}\n"
                f"Tablet-IP: {TABLET_IP}\n"
                "Keep-awake konnte das Tablet nicht erreichen "
                "(WLAN-Idle oder aus).\n"
            ),
        )
        return 1

    if args.check or args.usb_event:
        status = adb_healthcheck()
    else:
        ok = adb_verbinden()
        status = {"ok": ok, "detail": "connected" if ok else "failed",
                  "via": "", "usb": False, "tcp5555": False}
        if ok:
            status = adb_healthcheck()

    if status["ok"]:
        try:
            harden_tablet_network()
        except Exception as exc:  # noqa: BLE001
            log(f"WARNUNG: harden_tablet_network: {exc}")
        log(f"ADB OK via {status.get('via')}: {status.get('detail')}")
        return 0

    log(f"ADB FAIL: {status.get('detail')}")
    if args.check or args.usb_event:
        send_alert(
            "ADB offline – Tablet/WLAN prüfen",
            (
                f"Zeit: {datetime.now().isoformat(timespec='seconds')}\n"
                f"Tablet-IP: {TABLET_IP}\n"
                f"Detail: {status.get('detail')}\n\n"
                "Häufige Ursachen:\n"
                "- Fire WLAN-Idle (Keep-awake Cron alle 2 Min aktiv)\n"
                "- Tablet aus / WLAN getrennt / Akku\n"
                "- Nach Reboot: kurz USB → tcpip 5555\n"
            ),
        )
    return 1


if __name__ == "__main__":
    sys.exit(main())
