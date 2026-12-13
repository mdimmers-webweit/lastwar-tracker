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
    BASE_DIR,
    TABLET_IP,
    adb_healthcheck,
    adb_verbinden,
    harden_tablet_network,
    keep_tablet_awake,
    log,
    ping_tablet,
)
from src.notify import send_alert  # noqa: E402


WIFI_ONLY_STATE = Path(BASE_DIR) / "results" / "adb_wifi_only_warned.txt"


def wifi_only_warning_due(status: dict, today: str, last_warned: str) -> bool:
    """ADB works, but only over WLAN (USB missing): warn once per day."""
    return bool(status.get("ok")) and not status.get("usb") and last_warned != today


def fail_subject(tablet_reachable: bool) -> str:
    """Tablet answers ping but ADB is closed = typically after a tablet reboot."""
    if tablet_reachable:
        return "Tablet erreichbar, ADB-Port zu – WLAN-Debugging einschalten"
    return "ADB offline – Tablet/WLAN prüfen"


def _warn_wifi_only(status: dict) -> None:
    today = datetime.now().date().isoformat()
    try:
        last = WIFI_ONLY_STATE.read_text(encoding="utf-8").strip()
    except OSError:
        last = ""
    if not wifi_only_warning_due(status, today, last):
        return
    sent = send_alert(
        "ADB nur über WLAN – USB fehlt",
        (
            f"Zeit: {datetime.now().isoformat(timespec='seconds')}\n"
            f"Verbindung: {status.get('detail')}\n\n"
            "Captures laufen, aber ohne USB-Rückfall. Nach einem Tablet-Neustart\n"
            "ist der WLAN-Port zu und ADB fällt ganz aus.\n"
            "USB-Kabel bzw. Hub prüfen. Diese Meldung kommt höchstens einmal am Tag.\n"
        ),
    )
    if sent:
        try:
            WIFI_ONLY_STATE.parent.mkdir(parents=True, exist_ok=True)
            WIFI_ONLY_STATE.write_text(today, encoding="utf-8")
        except OSError as exc:
            log(f"WARNUNG: {WIFI_ONLY_STATE} nicht schreibbar: {exc}")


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
        if args.check and not status.get("usb"):
            _warn_wifi_only(status)
        return 0

    log(f"ADB FAIL: {status.get('detail')}")
    if args.check or args.usb_event:
        reachable = ping_tablet()
        hint = (
            "Das Tablet antwortet im WLAN, aber ADB ist zu (typisch nach Neustart).\n"
            "Am Tablet: Einstellungen > Entwickleroptionen > WLAN-Debugging einschalten.\n\n"
            if reachable else ""
        )
        send_alert(
            fail_subject(reachable),
            (
                f"Zeit: {datetime.now().isoformat(timespec='seconds')}\n"
                f"Tablet-IP: {TABLET_IP}\n"
                f"Detail: {status.get('detail')}\n\n"
                f"{hint}"
                "Häufige Ursachen:\n"
                "- Fire WLAN-Idle (Keep-awake Cron alle 2 Min aktiv)\n"
                "- Tablet aus / WLAN getrennt / Akku\n"
                "- Nach Reboot: kurz USB → tcpip 5555\n"
            ),
        )
    return 1


if __name__ == "__main__":
    sys.exit(main())
