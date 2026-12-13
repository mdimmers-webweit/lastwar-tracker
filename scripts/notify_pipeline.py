#!/usr/bin/env python3
"""Pipeline-Abschlussmeldung (✅/⚠️/❌) aus den Cron-Scripts.

    python3 scripts/notify_pipeline.py --pipeline morning --since 1793000000 \
        --step capture:vs=0 --step analyze=3 --step maintain=0 [--dry-run]
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.notify import notify_pipeline_result  # noqa: E402


def _parse_step(raw: str) -> tuple[str, int]:
    name, sep, rc = raw.rpartition("=")
    if not sep or not name:
        raise argparse.ArgumentTypeError(f"--step erwartet name=rc, bekam {raw!r}")
    try:
        return name, int(rc)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(f"rc in {raw!r} ist keine Zahl") from exc


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--pipeline", required=True)
    p.add_argument("--since", type=float, default=None, help="Epoch-Start (für Result-Zählung)")
    p.add_argument("--step", type=_parse_step, action="append", default=[])
    p.add_argument("--dry-run", action="store_true")
    args = p.parse_args()
    ok = notify_pipeline_result(
        args.pipeline, args.step, since_epoch=args.since, dry_run=args.dry_run
    )
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
