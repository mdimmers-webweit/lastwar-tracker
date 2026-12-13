#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""scripts/health_check.py — Aktualität + Vollständigkeit prüfen, bei Lücken alarmieren.

Läuft am Ende jeder Cron-Pipeline. Exit 1 bei Problemen (Alarm wurde gesendet).
  python3 scripts/health_check.py [--no-alert]
"""

import argparse
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from src.analyze.base import log  # noqa: E402
from src.capture.base import game_date_at, game_now  # noqa: E402
from src.health import format_report, run_health_check  # noqa: E402
from src.notify import send_alert  # noqa: E402


def main() -> int:
    p = argparse.ArgumentParser(description="Daten-Health-Check")
    p.add_argument("--no-alert", action="store_true", help="nur ausgeben, nichts senden")
    args = p.parse_args()

    try:
        findings = run_health_check(game_date_at(game_now()))
    except Exception as exc:  # Sheet/IO down: that itself is worth an alert
        log(f"Health-Check abgebrochen: {exc}")
        if not args.no_alert:
            send_alert("Health-Check fehlgeschlagen", f"Abbruch: {exc}")
        return 1

    ok, report = format_report(findings)
    log("=== Health-Check ===\n" + report)
    if not ok and not args.no_alert:
        send_alert("Daten unvollständig", report)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
