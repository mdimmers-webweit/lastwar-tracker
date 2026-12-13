#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""src/health.py — Daten-Health-Check: Aktualität + Vollständigkeit je Workflow.

Grund: Die Season wurde 6 Wochen lang als "Offseason" übersprungen, ohne dass
es auffiel (Exit 0). Dieser Check vergleicht nach jedem Lauf, ob jede
Kategorie frische Daten hat und ob jedes aktive Mitglied erkannt wurde.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from datetime import date

from src.analyze.base import (
    CONFIG_DIR,
    list_result_files,
    load_name_corrections,
    load_result,
    match_ocr_to_member,
    name_key,
    read_active_member_keys,
    read_members_base,
    resolve_ocr_name,
)

HEALTH_CONFIG = os.path.join(CONFIG_DIR, "health.json")


@dataclass(frozen=True)
class Check:
    label: str
    prefix: str
    max_age_days: int
    # True: list shows every member, missing = capture/OCR problem.
    # False: list omits members (VS hides 0 points), missing = info only.
    complete_list: bool = True


CHECKS = (
    Check("VS", "vs_rang", 2, complete_list=False),
    Check("Spende", "staerke_spende", 2),
    Check("Kills", "staerke_kills", 8),
    Check("Online", "members_online", 1),
    # Season rankings list only members with points (like VS): missing = info.
    Check("Season Mutual Assistance", "season_support", 2, complete_list=False),
    Check("Season Clean Up", "season_cleanup", 2, complete_list=False),
    Check("Season Conquest", "season_conquest", 2, complete_list=False),
    Check("Season Defeat", "season_defeat", 2, complete_list=False),
)


@dataclass
class Finding:
    label: str
    problems: list[str] = field(default_factory=list)
    infos: list[str] = field(default_factory=list)


def _latest_by_day(prefix: str) -> dict | None:
    """Result with the newest game day ("datum"), ties broken by mtime."""
    best, best_key = None, None
    for path in list_result_files(prefix):
        data = load_result(path)
        key = (str(data.get("datum") or ""), os.path.getmtime(path))
        if best_key is None or key > best_key:
            best, best_key = data, key
    return best


def missing_members(entries: list[dict], member_keys: dict[str, str],
                    active: set[str], corrections: dict[str, str]) -> list[str]:
    """Active members not matched by any OCR row (display names, sorted)."""
    seen = set()
    for e in entries:
        key = name_key(resolve_ocr_name(str(e.get("name", "")), corrections))
        mk = match_ocr_to_member(key, member_keys)
        if mk:
            seen.add(mk)
    return sorted((member_keys.get(k, k) for k in active - seen), key=str.lower)


def evaluate(check: Check, latest: dict | None, today: date, missing: list[str],
             exempt: set[str]) -> Finding:
    """Pure evaluation of one workflow (unit-tested)."""
    f = Finding(check.label)
    if latest is None:
        f.problems.append("keine Daten vorhanden")
        return f
    try:
        day = date.fromisoformat(str(latest.get("datum") or "")[:10])
    except ValueError:
        f.problems.append(f"ungültiges Datum {latest.get('datum')!r}")
        return f
    age = (today - day).days
    if age > check.max_age_days:
        f.problems.append(f"letzte Daten vom {day.isoformat()} ({age} Tage alt)")
    if not (latest.get("eintraege") or []):
        f.problems.append(f"letzter Capture ({day.isoformat()}) ohne Einträge")
        return f
    missing = [m for m in missing if name_key(m) not in exempt]
    if missing:
        text = f"{len(missing)} aktive Mitglieder nicht erkannt: {', '.join(missing)}"
        (f.problems if check.complete_list else f.infos).append(text)
    return f


def _load_exempt() -> dict[str, set[str]]:
    """Per-workflow exceptions, e.g. title holders without online time."""
    if not os.path.isfile(HEALTH_CONFIG):
        return {}
    with open(HEALTH_CONFIG, encoding="utf-8") as fh:
        raw = json.load(fh)
    return {k: {name_key(n) for n in v} for k, v in (raw.get("exempt") or {}).items()}


ONLINE_PREFIX = "members_online"
# R4 sit in the "Leadership" group, which the capture deliberately never opens.
ONLINE_EXEMPT_ROLES = {"R4"}


def _online_check(check: Check, latest: dict | None) -> Check:
    """A complete member list hides only long-offline members: info, not error."""
    if check.prefix == ONLINE_PREFIX and latest and latest.get("list_complete"):
        return Check(check.label, check.prefix, check.max_age_days, complete_list=False)
    return check


def run_health_check(today: date) -> list[Finding]:
    names, _row, role_of = read_members_base()
    member_keys = {name_key(n): n for n in names}
    active = read_active_member_keys()
    corrections = load_name_corrections()
    exempt = _load_exempt()
    exempt.setdefault(ONLINE_PREFIX, set()).update(
        k for k, r in role_of.items() if r in ONLINE_EXEMPT_ROLES)
    findings = []
    for check in CHECKS:
        latest = _latest_by_day(check.prefix)
        missing = (missing_members(latest.get("eintraege") or [], member_keys, active, corrections)
                   if latest else [])
        findings.append(evaluate(_online_check(check, latest), latest, today, missing,
                                 exempt.get(check.prefix, set())))
    return findings


def format_report(findings: list[Finding]) -> tuple[bool, str]:
    """→ (ok, text)."""
    lines, ok = [], True
    for f in findings:
        if f.problems:
            ok = False
            lines += [f"✗ {f.label}: {p}" for p in f.problems]
        else:
            lines.append(f"✓ {f.label}")
        lines += [f"  ℹ {i}" for i in f.infos]
    return ok, "\n".join(lines)
