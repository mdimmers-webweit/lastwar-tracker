#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Verify DawN - Base Active covers every real name in recent OCR results.

After members/OCR/Base updates, run::

    python3 scripts/verify_roster_completeness.py

Alliance size varies — there is **no** fixed Active headcount target.

Exit 0 when every real OCR name is on Base with Active=1 (minus known
leavers and obvious OCR junk). Exit 3 when the missing-name list is
non-empty; exit 1 when the audit itself crashed (e.g. Sheet error).
Active count alone is never pass/fail criteria.
"""

from __future__ import annotations

import argparse
import re
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.analyze.base import (  # noqa: E402
    MEMBER_ACTIVE_COL,
    MEMBER_NAME_COL,
    MEMBER_ROLE_COL,
    MEMBERS_TAB,
    get_or_create_worksheet,
    list_result_files,
    load_name_corrections,
    load_result,
    match_ocr_to_member,
    name_key,
    resolve_ocr_name,
)

# Exit 3 = Audit lief, Namen fehlen (Warnung). Exit 1 = Audit selbst kaputt (z. B. Sheet-Fehler).
EXIT_MISSING = 3

# Alliance-owned result prefixes (not opponent ladders).
DEFAULT_PREFIXES = ("staerke_spende", "vs_rang", "staerke_kills")

# Confirmed leavers — appear in OCR sometimes; do not flag as missing / re-add.
KNOWN_LEAVERS: set[str] = {
    "pepsizer0",
    "ctpahhik",
}

# Substrings in name_key → treat as UI/alliance-tag junk, not a player.
JUNK_KEY_SUBSTRINGS: tuple[str, ...] = (
    "receiv",
    "dauntlesswarborn",
    "gooddaysahead",
)

# Exact keys that are repeated OCR garbage (donations/VS noise).
JUNK_KEYS: set[str] = {
    "ee",
    "oe",
    "aoe",
    "ic",
    "wweeee",
    "eprraasnt",
    "iwiayavi",
}

MIN_KEY_LEN = 3
MIN_SIGHTINGS_FOR_SHORT = 2  # keys of length 3 need ≥2 sightings


def _is_junk_key(key: str) -> bool:
    if not key or len(key) < MIN_KEY_LEN:
        return True
    if key in JUNK_KEYS:
        return True
    if any(sub in key for sub in JUNK_KEY_SUBSTRINGS):
        return True
    # Repeated single char / nonsense (eeee, aaaa)
    if len(set(key)) <= 1:
        return True
    if re.fullmatch(r"[a-z]{1,2}", key):
        return True
    return False


def _is_known_leaver(key: str) -> bool:
    return any(leave in key or key in leave for leave in KNOWN_LEAVERS)


def _read_active() -> list[dict]:
    ws = get_or_create_worksheet(MEMBERS_TAB)
    values = ws.get_all_values()
    active: list[dict] = []
    for idx, row in enumerate(values[1:], start=2):
        if len(row) <= MEMBER_NAME_COL:
            continue
        name = row[MEMBER_NAME_COL].strip()
        if not name:
            continue
        act = row[MEMBER_ACTIVE_COL].strip() if len(row) > MEMBER_ACTIVE_COL else ""
        if act != "1":
            continue
        role = row[MEMBER_ROLE_COL].strip() if len(row) > MEMBER_ROLE_COL else ""
        key = name_key(name)
        if not key:
            continue
        active.append({"row": idx, "role": role, "name": name, "key": key})
    return active


def _collect_ocr_names(prefixes: tuple[str, ...]) -> dict[str, dict]:
    corrections = load_name_corrections()
    out: dict[str, dict] = defaultdict(
        lambda: {"display": "", "raw": set(), "sources": set(), "count": 0}
    )
    for pref in prefixes:
        for path in list_result_files(pref):
            data = load_result(path)
            datum = data.get("datum", "") or "?"
            wf = data.get("workflow", pref)
            for entry in data.get("eintraege", []):
                raw = str(entry.get("name", "")).strip()
                if not raw or "\n" in raw:
                    continue
                resolved = resolve_ocr_name(raw, corrections)
                key = name_key(resolved)
                if not key:
                    continue
                out[key]["display"] = resolved
                out[key]["raw"].add(raw)
                out[key]["sources"].add(f"{wf}:{datum}")
                out[key]["count"] += 1
    return out


def audit(prefixes: tuple[str, ...] = DEFAULT_PREFIXES) -> dict:
    active = _read_active()
    active_by_key = {r["key"]: r for r in active}
    ocr = _collect_ocr_names(prefixes)

    missing: list[dict] = []
    matched_active: set[str] = set()
    skipped_junk: list[str] = []
    skipped_leavers: list[str] = []

    for key, info in sorted(ocr.items(), key=lambda kv: kv[1]["display"].lower()):
        if _is_known_leaver(key):
            skipped_leavers.append(info["display"])
            continue
        if _is_junk_key(key):
            skipped_junk.append(info["display"])
            continue
        if len(key) == MIN_KEY_LEN and info["count"] < MIN_SIGHTINGS_FOR_SHORT:
            skipped_junk.append(info["display"])
            continue

        mk = match_ocr_to_member(key, active_by_key.keys())
        if mk:
            matched_active.add(mk)
            continue

        missing.append(
            {
                "key": key,
                "display": info["display"],
                "raw": sorted(info["raw"]),
                "sources": sorted(info["sources"]),
                "count": info["count"],
            }
        )

    extras = [r for r in active if r["key"] not in matched_active]
    return {
        "active_count": len(active),
        "ocr_keys": len(ocr),
        "missing": missing,
        "extras": extras,
        "skipped_junk": skipped_junk,
        "skipped_leavers": skipped_leavers,
        "active": active,
    }


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument(
        "--include-vs-opp",
        action="store_true",
        help="Also scan vs_opp (noisy: many opponent names). Default: alliance lists only.",
    )
    p.add_argument(
        "--show-extras",
        action="store_true",
        help="List Active members not seen in recent OCR (OK on quiet days).",
    )
    p.add_argument(
        "--show-junk",
        action="store_true",
        help="List OCR keys skipped as junk.",
    )
    args = p.parse_args(argv)

    prefixes = DEFAULT_PREFIXES
    if args.include_vs_opp:
        prefixes = DEFAULT_PREFIXES + ("vs_opp",)

    result = audit(prefixes)
    active_n = result["active_count"]
    missing = result["missing"]

    print(f"DawN - Base Active: {active_n}")
    print(f"OCR unique keys ({', '.join(prefixes)}): {result['ocr_keys']}")
    print(f"Missing from Active: {len(missing)}")
    for m in missing:
        print(
            f"  MISSING  {m['display']!r}  key={m['key']}  "
            f"n={m['count']}  src={m['sources']}  raw={m['raw']}"
        )

    if args.show_extras and result["extras"]:
        print(
            f"Active never in recent OCR: {len(result['extras'])} "
            "(informational; OK on quiet days — not a failure)"
        )
        for r in result["extras"]:
            print(f"  EXTRA?  {r['name']}  ({r['role']})  row={r['row']}")

    if args.show_junk and result["skipped_junk"]:
        print(f"Skipped junk ({len(result['skipped_junk'])}): "
              + ", ".join(sorted(set(result["skipped_junk"]))[:40]))
    if result["skipped_leavers"]:
        print(
            "Known leavers seen in OCR (ignored): "
            + ", ".join(sorted(set(result["skipped_leavers"])))
        )

    if missing:
        print(
            f"FAIL: {len(missing)} name(s) in OCR not Active on Base "
            f"(Active={active_n}; fix missing list, not headcount)."
        )
        return EXIT_MISSING

    print(
        f"OK: roster complete — zero missing OCR names "
        f"(Active={active_n}, informational only)."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
