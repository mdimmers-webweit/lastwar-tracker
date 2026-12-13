#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""src/analyze/presence.py — Last-Online + Allianzgeschenk → Dashboard-Payload."""

from __future__ import annotations

import json
import os
import re
from collections import Counter
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from src.analyze.base import (
    RESULT_DIR,
    ask_claude,
    list_result_files,
    load_name_corrections,
    load_result,
    log,
    match_ocr_to_member,
    name_key,
    parse_json,
    pending_manifests,
    read_active_member_keys,
    read_members_base,
    resolve_ocr_name,
    save_manifest,
    save_result,
)

OFFLINE_FLAG_HOURS = 8
BERLIN = ZoneInfo("Europe/Berlin")
HISTORY_PATH = Path(RESULT_DIR) / "presence_history.json"
# v2: snapshots carry "seen" (all readings, not only flagged ones) so that
# online evidence can expose implausible OCR values.
HISTORY_VERSION = 2
# "Vor X Std." is floored to full hours -> derived last-online moves by ~1h
# between captures. Day labels ("Vor 2 Tagen") are only accurate to a day.
LAST_ONLINE_TOLERANCE_H = 2.0
LAST_ONLINE_TOLERANCE_DAYS_H = 24.0
DAY_LABEL_MIN_HOURS = 48.0
# Sheet-Fehler beim Roster-Lesen (Export meldet dann "degraded" statt ✓).
ROSTER_ERRORS: list[str] = []

_RE_VOR_STD = re.compile(
    r"vor\s*(\d+)\s*(?:std|stunde|stunden|h)\b",
    re.IGNORECASE,
)
_RE_VOR_MIN = re.compile(
    r"vor\s*(\d+)\s*(?:min|minute|minuten)\b",
    re.IGNORECASE,
)
_RE_VOR_TAG = re.compile(
    r"vor\s*(\d+)\s*(?:tag|tage|tagen|d)\b",
    re.IGNORECASE,
)
_RE_GIFT_NAME = re.compile(
    r"^(.+?)\s+siegt\s+über\b",
    re.IGNORECASE,
)


def _parse_hours_offline(text: str) -> float | None:
    """Parse German Last-Online labels → hours.

    Accepts spaced and tight OCR forms: "Vor 8 Std.", "Vor8Std.", "Vor 30 Min.",
    "Online", and "Vor 2 Tag(en)" → 48h.
    """
    t = (text or "").strip().lower().replace(",", ".")
    if not t:
        return None
    if "online" in t and "vor" not in t:
        return 0.0
    m = _RE_VOR_TAG.search(t)
    if m:
        return float(m.group(1)) * 24.0
    m = _RE_VOR_STD.search(t)
    if m:
        return float(m.group(1))
    m = _RE_VOR_MIN.search(t)
    if m:
        return float(m.group(1)) / 60.0
    return None


def _vision_members_online(screens: list[str]) -> list[dict]:
    prompt = f"""You will receive {len(screens)} screenshots of the Last War alliance member list (German UI: Mitgliederliste).

Extract EVERY visible member row from the scrollable list.
Also extract the R5 leader at the top: the name in the bar next to the "R5" badge, with the
time label shown on the leader's avatar (e.g. "Vor 4 Std."). Extract the leader only once.
Skip the four title cards below the leader (Kriegsherr / Rekrutierer / Muse / Verwalter):
they show no time label.

For each row return:
- "name": player name exactly as shown (without alliance tag under the name)
- "hours_offline": number of hours since last online.
  Parse German timestamps:
  - "Vor 0 Std." / "Vor 2 Std." / "Vor2Std." → 0 / 2 / 2
  - "Vor 30 Min." → 0.5
  - "Vor 2 Tag." / "Vor 2 Tagen" → 48
  - "Online" → 0
  If unclear, omit the row.

Return ONLY valid JSON:
{{
  "screens": [
    {{
      "eintraege": [
        {{"name":"PlayerName","hours_offline":13}}
      ]
    }}
  ]
}}"""
    raw = ask_claude(screens, prompt)
    data = parse_json(raw)
    out: list[dict] = []
    for screen in data.get("screens", []):
        for e in screen.get("eintraege") or []:
            name = str(e.get("name", "")).strip()
            if not name:
                continue
            try:
                hours = float(e.get("hours_offline"))
            except (TypeError, ValueError):
                hours = _parse_hours_offline(str(e.get("hours_offline", "")))
            if hours is None or hours < 0:
                continue
            out.append({"name": name, "hours_offline": hours})
    return out


def _vision_alliance_gifts(screens: list[str]) -> list[dict]:
    prompt = f"""You will receive {len(screens)} screenshots of Last War "Allianzgeschenk" (Alliance Gift) feed.

Each gift row looks like: "<PlayerName> siegt über <something>." plus a time and +points.
Extract the player name that earned the gift (the name BEFORE "siegt über").

Return ONLY valid JSON:
{{
  "screens": [
    {{
      "eintraege": [
        {{"name":"PlayerName"}}
      ]
    }}
  ]
}}

Rules:
- One entry per gift row
- Keep names exactly as shown
- Skip headers / "Alles abholen" / level bars"""
    raw = ask_claude(screens, prompt)
    data = parse_json(raw)
    out: list[dict] = []
    for screen in data.get("screens", []):
        for e in screen.get("eintraege") or []:
            name = str(e.get("name", "")).strip()
            if not name:
                continue
            m = _RE_GIFT_NAME.match(name)
            if m:
                name = m.group(1).strip()
            out.append({"name": name})
    return out


def analyze_members_online_manifest(manifest: dict) -> dict:
    screens = manifest.get("screens", [])
    collected: list[dict] = []
    for i in range(0, len(screens), 6):
        chunk = screens[i : i + 6]
        collected.extend(_vision_members_online(chunk))
    return {
        "workflow": "members_online",
        "datum": manifest.get("date", ""),
        "captured_at": manifest.get("captured_at", ""),
        "list_complete": bool(manifest.get("list_complete", False)),
        "eintraege": collected,
    }


def analyze_alliance_gifts_manifest(manifest: dict) -> dict:
    screens = manifest.get("screens", [])
    collected: list[dict] = []
    for i in range(0, len(screens), 6):
        chunk = screens[i : i + 6]
        collected.extend(_vision_alliance_gifts(chunk))
    return {
        "workflow": "alliance_gifts",
        "datum": manifest.get("date", ""),
        "captured_at": manifest.get("captured_at", ""),
        "eintraege": collected,
    }


def _ocr_pending(prefix: str, analyze_fn) -> int:
    n = 0
    for path, manifest in pending_manifests(prefix):
        log(f"{prefix}: OCR {path}")
        result = analyze_fn(manifest)
        out = save_result(path, result)
        manifest["ocr_done"] = True
        manifest["ocr_done_at"] = datetime.now().isoformat()
        manifest["result_json_path"] = out
        save_manifest(path, manifest)
        n += 1
        log(f"{prefix} OCR abgeschlossen: {len(result.get('eintraege') or [])} Einträge")
    return n


def rebuild_presence_results() -> None:
    """OCR offene Manifeste für Mitglieder-Online + Allianzgeschenk."""
    a = _ocr_pending("members_online", analyze_members_online_manifest)
    b = _ocr_pending("alliance_gifts", analyze_alliance_gifts_manifest)
    if a == 0 and b == 0:
        log("Presence: keine neuen Manifeste")


def _latest_result_path(prefix: str) -> str | None:
    """Neueste Result-Datei nach mtime (nicht nur Basename-Uhrzeit)."""
    paths = list_result_files(prefix)
    if not paths:
        return None
    paths.sort(key=lambda p: os.path.getmtime(p))
    return paths[-1]


def _latest_result(prefix: str) -> dict | None:
    path = _latest_result_path(prefix)
    return load_result(path) if path else None


def _resolve_member(
    raw_name: str,
    corrections: dict[str, str],
    member_keys: dict[str, str],
    active_keys: set[str],
) -> str | None:
    """OCR-Name → Anzeigename (Active only)."""
    resolved = resolve_ocr_name(raw_name, corrections)
    mk = match_ocr_to_member(name_key(resolved), member_keys)
    if not mk:
        return None
    if active_keys and mk not in active_keys:
        return None
    return member_keys.get(mk) or resolved


def _parse_game_date(raw: str) -> date | None:
    s = (raw or "").strip()
    if not s:
        return None
    try:
        return date.fromisoformat(s[:10])
    except ValueError:
        return None


def _iso_week_key(d: date) -> str:
    y, w, _ = d.isocalendar()
    return f"{y}-W{w:02d}"


def _game_date_today() -> date:
    """Spieltag Europe/Berlin (Reset 03:00 MEZ / 04:00 MESZ)."""
    now = datetime.now(BERLIN)
    reset = 4 if now.dst() else 3
    if now.hour < reset:
        return (now - timedelta(days=1)).date()
    return now.date()


def _mtime_iso(path: str) -> str:
    try:
        ts = os.path.getmtime(path)
        return datetime.fromtimestamp(ts, BERLIN).isoformat(timespec="seconds")
    except OSError:
        return datetime.now(BERLIN).isoformat(timespec="seconds")


def _load_history() -> dict:
    if not HISTORY_PATH.is_file():
        return {"version": HISTORY_VERSION, "threshold_hours": OFFLINE_FLAG_HOURS, "snapshots": []}
    try:
        data = json.loads(HISTORY_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        log(f"presence_history: lesefehler ({exc}) — neu")
        return {"version": HISTORY_VERSION, "threshold_hours": OFFLINE_FLAG_HOURS, "snapshots": []}
    if not isinstance(data, dict):
        return {"version": HISTORY_VERSION, "threshold_hours": OFFLINE_FLAG_HOURS, "snapshots": []}
    snaps = data.get("snapshots")
    if not isinstance(snaps, list):
        snaps = []
    return {
        "version": HISTORY_VERSION,
        "threshold_hours": float(data.get("threshold_hours") or OFFLINE_FLAG_HOURS),
        "snapshots": snaps,
    }


def _save_history(history: dict) -> None:
    HISTORY_PATH.parent.mkdir(parents=True, exist_ok=True)
    history["version"] = HISTORY_VERSION
    history["threshold_hours"] = OFFLINE_FLAG_HOURS
    HISTORY_PATH.write_text(
        json.dumps(history, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


def _hours_by_member_from_result(
    online_raw: dict,
    corrections: dict[str, str],
    member_keys: dict[str, str],
    active_keys: set[str],
) -> dict[str, tuple[str, float]]:
    """name_key → (display_name, min hours_offline).

    The same row often appears twice (scroll overlap). If the two OCR values
    disagree, the lower one wins: an "online" reading is evidence, a high
    value is the typical misread ("Vor 8 Std." read as 8 days).
    """
    hours_by_key: dict[str, tuple[str, float]] = {}
    for e in online_raw.get("eintraege") or []:
        raw_name = str(e.get("name", "")).strip()
        if not raw_name:
            continue
        matched = _resolve_member(raw_name, corrections, member_keys, active_keys)
        if not matched:
            continue
        key = name_key(matched)
        try:
            hours = float(e.get("hours_offline"))
        except (TypeError, ValueError):
            hours = _parse_hours_offline(str(e.get("hours_offline", "")))
        if hours is None or hours < 0:
            continue
        prev = hours_by_key.get(key)
        if prev is None or hours < prev[1]:
            hours_by_key[key] = (matched, hours)
    return hours_by_key


def infer_missing(
    seen: list[dict], expected: dict[str, str], list_complete: bool
) -> list[dict]:
    """Lower-bound readings for expected members missing from a full capture.

    The game sorts the member list by last-online and hides the longest-offline
    members. If the capture reached the list end, a missing member was offline
    at least as long as the visible rows. The second-highest visible value is
    used (one inflated OCR value must not raise everyone's bound).
    """
    if not list_complete or not seen:
        return []
    hours = sorted(e["hours_offline"] for e in seen)
    bound = hours[-2] if len(hours) >= 2 else hours[-1]
    present = {name_key(e["name"]) for e in seen}
    return [
        {"name": display, "hours_offline": round(bound, 1), "inferred": True}
        for key, display in sorted(expected.items())
        if key not in present
    ]


def _snapshot_from_result_path(
    path: str,
    corrections: dict[str, str],
    member_keys: dict[str, str],
    active_keys: set[str],
    offline_flag_hours: float,
    expected: dict[str, str] | None = None,
) -> dict | None:
    raw = load_result(path)
    if not (raw.get("eintraege") or []):
        return None
    game_d = _parse_game_date(str(raw.get("datum") or ""))
    if game_d is None:
        # Fallback: mtime as Berlin calendar day (not ideal, better than drop)
        try:
            game_d = datetime.fromtimestamp(os.path.getmtime(path), BERLIN).date()
        except OSError:
            return None
    hours_by = _hours_by_member_from_result(raw, corrections, member_keys, active_keys)
    seen = [
        {"name": name, "hours_offline": round(h, 1)}
        for name, h in ((v[0], v[1]) for v in hours_by.values())
    ]
    seen.sort(key=lambda x: x["name"].lower())
    seen += infer_missing(seen, expected or {}, bool(raw.get("list_complete")))
    offline = [e for e in seen if e["hours_offline"] >= offline_flag_hours]
    offline.sort(key=lambda x: (-x["hours_offline"], x["name"].lower()))
    snap_id = Path(path).name.replace(".result.json", "")
    captured = str(raw.get("captured_at") or "").strip() or _mtime_iso(path)
    return {
        "id": snap_id,
        "captured_at": captured,
        "game_date": game_d.isoformat(),
        "iso_week": _iso_week_key(game_d),
        "sampled": len(hours_by),
        "seen": seen,
        "offline": offline,
        "offline_count": len(offline),
    }


# Roles (Base column A) from the last _roster_maps() call. Only R3 members are
# in the scrollable list; R4 sit in the never-opened "Leadership" group.
_ROLE_OF: dict[str, str] = {}
INFERRED_ROLE = "R3"


def _expected_in_list(member_keys: dict[str, str], active_keys: set[str]) -> dict[str, str]:
    return {k: member_keys[k] for k in active_keys
            if k in member_keys and _ROLE_OF.get(k) == INFERRED_ROLE}


def _roster_maps() -> tuple[dict[str, str], set[str], dict[str, str]] | None:
    """Active roster maps from Sheet; None if Sheet unavailable."""
    try:
        names, _row, role_of = read_members_base()
        member_keys = {name_key(n): n for n in names}
        active_keys = read_active_member_keys()
        corrections = load_name_corrections()
        _ROLE_OF.clear()
        _ROLE_OF.update(role_of)
        return member_keys, active_keys, corrections
    except Exception as exc:
        log(f"presence: roster/Sheet nicht verfügbar ({exc})")
        ROSTER_ERRORS.append(str(exc)[:200])
        return None


def sync_presence_history(
    offline_flag_hours: float = OFFLINE_FLAG_HOURS,
) -> dict:
    """Append missing members_online results into presence_history.json."""
    history = _load_history()
    roster = _roster_maps()
    if roster is None:
        log("presence_history: skip append (kein Roster) — bestehende Historie behalten")
        return history

    member_keys, active_keys, corrections = roster
    # Snapshots from before v2 lack "seen": rebuild them from their result
    # file when it still exists (otherwise keep the legacy "offline" list).
    snapshots = [s for s in history["snapshots"] if isinstance(s, dict)]
    known = {str(s.get("id")) for s in snapshots if "seen" in s}
    history["snapshots"] = [s for s in snapshots if "seen" in s]
    legacy = {str(s.get("id")): s for s in snapshots if "seen" not in s}
    added = 0
    for path in sorted(list_result_files("members_online")):
        snap_id = Path(path).name.replace(".result.json", "")
        if snap_id in known:
            continue
        legacy.pop(snap_id, None)
        snap = _snapshot_from_result_path(
            path, corrections, member_keys, active_keys, offline_flag_hours,
            expected=_expected_in_list(member_keys, active_keys),
        )
        if not snap:
            continue
        history["snapshots"].append(snap)
        known.add(snap_id)
        added += 1
    history["snapshots"].extend(legacy.values())

    history["snapshots"].sort(
        key=lambda s: (s.get("game_date") or "", s.get("captured_at") or "", s.get("id") or "")
    )
    # Keep ~90 days of snapshots (8h cadence → ~270/90d)
    if len(history["snapshots"]) > 400:
        history["snapshots"] = history["snapshots"][-400:]
    _save_history(history)
    if added:
        log(f"presence_history: +{added} Snapshots → {HISTORY_PATH}")
    return history


def _parse_captured(raw: str) -> datetime | None:
    """captured_at (ISO, naive = Berlin) → aware datetime."""
    try:
        dt = datetime.fromisoformat(str(raw or "").strip())
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=BERLIN)


def _tolerance_h(hours: float) -> float:
    if hours >= DAY_LABEL_MIN_HOURS:
        return LAST_ONLINE_TOLERANCE_DAYS_H
    return LAST_ONLINE_TOLERANCE_H


def _member_readings(history: dict) -> dict[str, list[dict]]:
    """name_key → chronological readings across all snapshots.

    v2 snapshots provide every reading ("seen"); legacy snapshots only the
    flagged ones ("offline"), which still allows episode de-duplication.
    """
    out: dict[str, list[dict]] = {}
    for snap in history.get("snapshots") or []:
        if not isinstance(snap, dict):
            continue
        captured = _parse_captured(snap.get("captured_at"))
        if captured is None:
            continue
        rows = snap["seen"] if "seen" in snap else snap.get("offline") or []
        for e in rows:
            name = str(e.get("name") or "").strip()
            try:
                hours = float(e.get("hours_offline"))
            except (TypeError, ValueError):
                continue
            if not name or hours < 0:
                continue
            out.setdefault(name_key(name), []).append({
                "name": name,
                "snap_id": str(snap.get("id") or ""),
                "iso_week": str(snap.get("iso_week") or ""),
                "hours": hours,
                "captured": captured,
                "last_online": captured - timedelta(hours=hours),
                "inferred": bool(e.get("inferred")),
            })
    for rows in out.values():
        rows.sort(key=lambda r: r["captured"])
    return out


def _split_plausible(readings: list[dict]) -> tuple[list[dict], list[dict]]:
    """Drop readings whose last-online lies before already proven online time.

    Real last-online can only move forward. A later capture claiming an
    earlier last-online contradicts the earlier one; the later (higher)
    value is the misread one in the observed data (e.g. 192h after 11h).
    """
    accepted: list[dict] = []
    rejected: list[dict] = []
    latest = None
    for r in readings:
        tol = timedelta(hours=_tolerance_h(r["hours"]))
        if latest is not None and r["last_online"] < latest - tol:
            if r.get("inferred"):
                # hidden member, but the bound overshoots proven online time:
                # cap at the time since then instead of dropping the absence
                capped = (r["captured"] - latest).total_seconds() / 3600
                accepted.append({**r, "hours": round(capped, 1), "last_online": latest})
                continue
            rejected.append(r)
            continue
        accepted.append(r)
        if r.get("inferred"):
            # a lower bound is no evidence of being online at that time
            continue
        latest = r["last_online"] if latest is None else max(latest, r["last_online"])
    return accepted, rejected


def _same_absence(r: dict, ep: dict, contiguous: bool) -> bool:
    """Does flagged reading r continue episode ep?

    Exact readings: same last-online (± tolerance). A lower bound only says
    "offline since at least ..." - it continues the episode as long as no
    reading in between showed the member back online.
    """
    if contiguous and (r.get("inferred") or ep["inferred_last"]):
        return True
    tol = timedelta(hours=_tolerance_h(r["hours"]))
    return abs(r["last_online"] - ep["last_online"]) <= tol


def _absence_episodes(readings: list[dict], threshold: float) -> list[dict]:
    """Group flagged readings of the same absence into one episode."""
    episodes: list[dict] = []
    contiguous = False  # previous reading was flagged (no online evidence since)
    for r in readings:
        if r["hours"] < threshold:
            contiguous = False
            continue
        last = episodes[-1] if episodes else None
        if last and _same_absence(r, last, contiguous):
            if r["hours"] > last["max_hours"]:
                last["max_hours"] = r["hours"]
                last["lower_bound"] = bool(r.get("inferred"))
            last["sightings"] += 1
            last["inferred_last"] = bool(r.get("inferred"))
            if not r.get("inferred"):
                last["last_online"] = r["last_online"]
        else:
            episodes.append({
                "name": r["name"],
                "iso_week": r["iso_week"],
                "last_online": r["last_online"],
                "max_hours": r["hours"],
                "sightings": 1,
                # max_hours is only a lower bound (member hidden by the game)
                "lower_bound": bool(r.get("inferred")),
                "inferred_last": bool(r.get("inferred")),
            })
        contiguous = True
    return episodes


def _analyze_history(history: dict, threshold: float) -> tuple[dict, set[tuple[str, str]]]:
    """→ ({name_key: episodes}, {(snap_id, name_key) rejected as implausible})."""
    episodes: dict[str, list[dict]] = {}
    rejected: set[tuple[str, str]] = set()
    for key, readings in _member_readings(history).items():
        accepted, dropped = _split_plausible(readings)
        rejected.update((r["snap_id"], key) for r in dropped)
        eps = _absence_episodes(accepted, threshold)
        if eps:
            episodes[key] = eps
    return episodes, rejected


def _aggregate_absences(
    history: dict,
    *,
    iso_week: str,
    offline_flag_hours: float,
) -> dict:
    """Count absences ≥threshold per member in the given ISO/VS week.

    One absence = one episode (same last-online), no matter how many captures
    saw it. An episode belongs to the week of its first flagged sighting.
    """
    episodes, rejected = _analyze_history(history, offline_flag_hours)
    per_member = []
    for eps in episodes.values():
        week = [e for e in eps if e["iso_week"] == iso_week]
        if week:
            longest = max(week, key=lambda e: e["max_hours"])
            per_member.append({
                "name": week[-1]["name"],
                "count": len(week),
                "max_hours": round(longest["max_hours"], 1),
                # True: "at least max_hours" (member hidden by the game)
                "max_hours_lower_bound": longest["lower_bound"],
            })
    per_member.sort(key=lambda x: (-x["count"], -x["max_hours"], x["name"].lower()))
    week_snaps = sum(
        1 for s in history.get("snapshots") or []
        if isinstance(s, dict) and str(s.get("iso_week") or "") == iso_week
    )
    week_total = int(sum(e["count"] for e in per_member))
    return {
        "threshold_hours": offline_flag_hours,
        "iso_week": iso_week,
        "snapshots": week_snaps,
        "per_member": per_member,
        "week_total": week_total,
        "rejected_readings": len(rejected),
        # VS-Zyklus = aktuelle ISO-/VS-Woche (kein Multi-Wochen-Zyklus im Code)
        "vs_cycle_total": week_total,
        "vs_cycle_note": "current_iso_week",
    }


def _empty_presence_block(offline_flag_hours: float = OFFLINE_FLAG_HOURS) -> dict:
    today = _game_date_today()
    return {
        "as_of": datetime.now(BERLIN).isoformat(timespec="seconds"),
        "offline_flag_hours": offline_flag_hours,
        "online": {
            "date": "",
            "sampled": 0,
            "offline": [],
            "offline_count": 0,
        },
        "gifts": {
            "date": "",
            "events": 0,
            "unique_members": 0,
            "unmatched_ocr": 0,
            "top": [],
            "no_gift": [],
            "no_gift_count": 0,
        },
        "absences": _aggregate_absences(
            {"snapshots": []},
            iso_week=_iso_week_key(today),
            offline_flag_hours=offline_flag_hours,
        ),
    }


def build_presence_dashboard_block(
    offline_flag_hours: float = OFFLINE_FLAG_HOURS,
) -> dict:
    """Aggregat für dashboard.json → Overview-Widgets (+ Abwesenheits-Historie)."""
    history = sync_presence_history(offline_flag_hours)
    current_week = _iso_week_key(_game_date_today())

    absences = _aggregate_absences(
        history,
        iso_week=current_week,
        offline_flag_hours=offline_flag_hours,
    )

    online_raw = _latest_result("members_online") or {}
    gifts_raw = _latest_result("alliance_gifts") or {}
    roster = _roster_maps()
    if roster is None:
        # Historie + Absences trotzdem; Snapshot-Listen leer bis Sheet wieder geht.
        block = _empty_presence_block(offline_flag_hours)
        block["absences"] = absences
        if online_raw.get("datum"):
            block["online"]["date"] = online_raw.get("datum") or ""
        if gifts_raw.get("datum"):
            block["gifts"]["date"] = gifts_raw.get("datum") or ""
        return block

    member_keys, active_keys, corrections = roster
    if not (online_raw.get("eintraege") or gifts_raw.get("eintraege")):
        block = _empty_presence_block(offline_flag_hours)
        block["absences"] = absences
        return block

    hours_by_key = _hours_by_member_from_result(
        online_raw, corrections, member_keys, active_keys
    )

    # Live list: hide values the history proves implausible (e.g. 192h for
    # someone seen online yesterday).
    latest_path = _latest_result_path("members_online") or ""
    latest_id = Path(latest_path).name.replace(".result.json", "")
    _eps, rejected = _analyze_history(history, offline_flag_hours)
    offline = [
        {"name": name, "hours_offline": round(h, 1)}
        for key, (name, h) in hours_by_key.items()
        if h >= offline_flag_hours and (latest_id, key) not in rejected
    ]
    # members hidden by the game in the latest full capture: "at least X h"
    latest_snap = next((s for s in history.get("snapshots") or []
                        if str(s.get("id")) == latest_id), {})
    offline += [
        {"name": e["name"], "hours_offline": e["hours_offline"], "inferred": True}
        for e in latest_snap.get("offline") or []
        if e.get("inferred") and (latest_id, name_key(e["name"])) not in rejected
    ]
    offline.sort(key=lambda x: (-x["hours_offline"], x["name"].lower()))

    gift_counts: Counter[str] = Counter()
    gift_display: dict[str, str] = {}
    unmatched_gifts = 0
    for e in gifts_raw.get("eintraege") or []:
        raw_name = str(e.get("name", "")).strip()
        if not raw_name:
            continue
        matched = _resolve_member(raw_name, corrections, member_keys, active_keys)
        if not matched:
            unmatched_gifts += 1
            continue
        key = name_key(matched)
        gift_counts[key] += 1
        gift_display[key] = matched

    gift_top = [
        {"name": gift_display[k], "count": c}
        for k, c in gift_counts.most_common(15)
    ]
    roster_keys = active_keys or set(member_keys.keys())
    no_gift = [
        {"name": member_keys.get(key, key)}
        for key in roster_keys
        if key not in gift_counts
    ]
    no_gift.sort(key=lambda x: x["name"].lower())

    return {
        "as_of": datetime.now(BERLIN).isoformat(timespec="seconds"),
        "offline_flag_hours": offline_flag_hours,
        "online": {
            "date": online_raw.get("datum") or "",
            "sampled": len(hours_by_key),
            "offline": offline,
            "offline_count": len(offline),
        },
        "gifts": {
            "date": gifts_raw.get("datum") or "",
            "events": int(sum(gift_counts.values())),
            "unique_members": len(gift_counts),
            "unmatched_ocr": unmatched_gifts,
            "top": gift_top,
            "no_gift": no_gift,
            "no_gift_count": len(no_gift),
        },
        "absences": absences,
    }
