#!/usr/bin/env python3
"""Export Dashboard + related Sheet tabs → dawn-dashboard/data/*.json."""

from __future__ import annotations

import csv
import json
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.analyze.activity import (
    VS_DAILY_MIN,
    VS_SAVE_MIN,
    _push_elevated_min,
)

ARCHIVE_DIR = ROOT / "archives" / "dashboard"
OUT_DIR = ROOT / "dawn-dashboard" / "data"
DASHBOARD_JSON = OUT_DIR / "dashboard.json"
LINKS_JSON = OUT_DIR / "links.json"
VS_WEEKS_JSON = OUT_DIR / "vs_weeks.json"
IMPORTANT_LINKS_CONFIG_URL = (
    "https://lastwar-dawn-important-links.pages.dev/config.json"
)
# Exit 3 = JSON geschrieben, aber nicht vollständig live (CSV-Fallback / Presence ohne Roster).
EXIT_DEGRADED = 3
DEGRADED: list[str] = []


def _game_date_berlin():
    now = datetime.now(ZoneInfo("Europe/Berlin"))
    reset = 4 if now.dst() else 3
    if now.hour < reset:
        return (now - timedelta(days=1)).date()
    return now.date()


def _format_de_points(value: int) -> str:
    return f"{value:,}".replace(",", ".")


def _normalize_champion(raw) -> dict | None:
    """Pass through known champion rule objects; drop junk.

    Champion types (vs_weeks[].champion.type) — Punkte-Regeln oder manuell
    (z.B. Bestes Outfit):
    - max_score — highest VS points (classic Push)
    - day_min — day hits where score >= day_min
    - save_exact_and_closest — exact day_target per day + closest sum over week_days
    - manual — free-text title + winners[] (not from VS points)
    """
    if not isinstance(raw, dict):
        return None
    ctype = str(raw.get("type") or "").strip().lower()
    if ctype not in ("max_score", "day_min", "save_exact_and_closest", "manual"):
        return None
    out: dict = {"type": ctype}
    if ctype == "save_exact_and_closest":
        try:
            target = int(raw.get("day_target"))
        except (TypeError, ValueError):
            target = VS_SAVE_MIN
        if target <= 0:
            target = VS_SAVE_MIN
        days = raw.get("week_days")
        if not isinstance(days, list) or not days:
            days = ["mon", "tue", "wed", "thu"]
        days = [str(d).strip().lower() for d in days if str(d).strip()]
        out["day_target"] = target
        out["week_days"] = days
        out["week_agg"] = str(raw.get("week_agg") or "closest_sum").strip().lower()
    elif ctype == "day_min":
        try:
            day_min = int(raw.get("day_min"))
        except (TypeError, ValueError):
            return None
        if day_min <= 0:
            return None
        out["day_min"] = day_min
    elif ctype == "manual":
        title = str(raw.get("title") or "").strip() or "Champion"
        winners_raw = raw.get("winners")
        winners: list[str] = []
        if isinstance(winners_raw, list):
            winners = [str(n).strip() for n in winners_raw if str(n).strip()]
        note = str(raw.get("note") or "").strip()
        out["title"] = title
        out["winners"] = winners
        if note:
            out["note"] = note
    return out


def _normalize_vs_weeks(weeks: list) -> list[dict]:
    """Drop legacy Save outlier ``max``; keep push elevated mins + champion rules."""
    out: list[dict] = []
    for item in weeks:
        try:
            year, week = int(item.get("year")), int(item.get("week"))
        except (TypeError, ValueError, AttributeError):
            continue
        mode = str(item.get("mode") or "push").strip().lower()
        if mode not in ("save", "push"):
            mode = "push"
        entry: dict = {"year": year, "week": week, "mode": mode}
        if mode == "push":
            elevated = _push_elevated_min(item.get("max"))
            if elevated:
                entry["max"] = elevated
        champ = _normalize_champion(item.get("champion"))
        if champ:
            entry["champion"] = champ
        out.append(entry)
    return out


def _week_key(item: dict) -> tuple[int, int] | None:
    try:
        return int(item["year"]), int(item["week"])
    except (KeyError, TypeError, ValueError):
        return None


def _merge_vs_weeks(remote: list, local: list) -> list[dict]:
    """Prefer remote mode/max; keep local champion when remote omits it."""
    local_by = {}
    for item in _normalize_vs_weeks(local):
        key = _week_key(item)
        if key:
            local_by[key] = item
    merged: list[dict] = []
    seen: set[tuple[int, int]] = set()
    for item in _normalize_vs_weeks(remote):
        key = _week_key(item)
        if not key:
            continue
        seen.add(key)
        loc = local_by.get(key)
        if loc and "champion" in loc and "champion" not in item:
            item = dict(item)
            item["champion"] = loc["champion"]
        merged.append(item)
    for key, item in local_by.items():
        if key not in seen:
            merged.append(item)
    merged.sort(key=lambda x: (int(x["year"]), int(x["week"])), reverse=True)
    return merged


def sync_vs_weeks_from_important_links() -> None:
    """Mirror remote vsWeeks into local file (Pi Analyze prefers local copy)."""
    import urllib.error
    import urllib.request

    local_weeks: list = []
    if VS_WEEKS_JSON.is_file():
        try:
            local_cfg = json.loads(VS_WEEKS_JSON.read_text(encoding="utf-8"))
            raw = local_cfg.get("vsWeeks")
            if isinstance(raw, list):
                local_weeks = raw
        except (OSError, json.JSONDecodeError):
            local_weeks = []

    try:
        request = urllib.request.Request(
            IMPORTANT_LINKS_CONFIG_URL,
            headers={"User-Agent": "lastwar-tracker"},
        )
        with urllib.request.urlopen(request, timeout=20) as resp:
            cfg = json.loads(resp.read().decode())
    except (OSError, urllib.error.URLError, json.JSONDecodeError) as exc:
        print(f"vs_weeks remote sync skipped ({exc})", file=sys.stderr)
        return
    weeks = cfg.get("vsWeeks")
    if not isinstance(weeks, list) or not weeks:
        return
    weeks = _merge_vs_weeks(weeks, local_weeks)
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    VS_WEEKS_JSON.write_text(
        json.dumps({"vsWeeks": weeks}, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


def merge_vs_weeks_into_payload(payload: dict) -> None:
    """Attach vs_weeks.json and always overlay meta for the current game ISO week.

    Monday (new ISO week) must flip Overview even when no vsWeeks entry exists yet —
    otherwise stale VSWeekNumber from last week stays „current“.
    """
    weeks: list = []
    if VS_WEEKS_JSON.is_file():
        try:
            cfg = json.loads(VS_WEEKS_JSON.read_text(encoding="utf-8"))
            raw = cfg.get("vsWeeks") or []
            if isinstance(raw, list):
                weeks = raw
        except (OSError, json.JSONDecodeError) as exc:
            print(f"vs_weeks.json skipped ({exc})", file=sys.stderr)
    if weeks:
        payload["vs_weeks"] = weeks

    iso = _game_date_berlin().isocalendar()
    key = (iso.year, iso.week)
    found = None
    for item in weeks:
        try:
            y, w = int(item.get("year")), int(item.get("week"))
        except (TypeError, ValueError):
            continue
        if (y, w) == key:
            found = item
            break

    mode = str((found or {}).get("mode") or "push").strip().lower()
    if mode not in ("push", "save"):
        mode = "push"
    meta = dict(payload.get("meta") or {})
    meta["GameDate"] = _game_date_berlin().isoformat()
    meta["VSWeekMode"] = mode
    meta["VSWeekYear"] = str(iso.year)
    meta["VSWeekNumber"] = str(iso.week)
    meta.pop("VSWeekMax", None)
    meta.pop("VSWeekOutlierMax", None)
    if mode == "push":
        elevated = _push_elevated_min((found or {}).get("max")) if found else None
        effective = elevated or VS_DAILY_MIN
        meta["VSWeekMin"] = _format_de_points(effective)
    else:
        meta["VSWeekMin"] = (
            f"MO–DO {_format_de_points(VS_SAVE_MIN)} · FR–SA OFFEN"
        )
    payload["meta"] = meta

def _name_key(label: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", label.lower())


LEGEND_KEY_BY_LABEL = {
    _name_key("KPI Kills"): "weight_kills",
    _name_key("KPI Donations"): "weight_donations",
    _name_key("KPI Season"): "weight_season",
    _name_key("KPI VS"): "weight_vs",
    _name_key("VS min (Fri–Sat / Push)"): "vs_min_daily",
    _name_key("VS min (Save Mon–Thu)"): "vs_min_save",
    _name_key("VS min (Save Tue–Thu)"): "vs_min_save",
    _name_key("Season Mutual Assistance"): "season_support",
    _name_key("Season Clean Up"): "season_cleanup",
    _name_key("Season Conquest"): "season_conquest",
    _name_key("Season Defeat"): "season_defeat",
}


def _parse_percent(raw: str) -> float | None:
    text = str(raw).strip().replace(" ", "").replace("%", "").replace(",", ".")
    if not text:
        return None
    try:
        value = float(text)
    except ValueError:
        return None
    if value > 1:
        value /= 100.0
    if value < 0:
        return None
    return value


def _parse_points(raw: str) -> int | None:
    text = str(raw).strip()
    if not text:
        return None
    lowered = text.lower().replace(" ", "")
    if "mio" in lowered or re.search(r"\d[,.]?\d*m$", lowered):
        numeric = re.sub(r"[^0-9,.]", "", text)
        if "," in numeric and "." in numeric:
            numeric = numeric.replace(".", "").replace(",", ".")
        elif "," in numeric:
            numeric = numeric.replace(",", ".")
        try:
            return int(float(numeric) * 1_000_000)
        except ValueError:
            return None
    digits = "".join(c for c in text if c.isdigit())
    return int(digits) if digits else None


def _parse_thp(raw: str) -> int | None:
    return _parse_points(raw)


def _parse_donations(raw: str) -> int:
    digits = "".join(c for c in str(raw) if c.isdigit())
    return int(digits) if digits else 0


def _parse_kills_pct(raw: str) -> float | None:
    text = str(raw).strip().replace(" ", "").replace("%", "").replace("+", "")
    text = text.replace(",", ".")
    if not text:
        return None
    try:
        value = float(text)
    except ValueError:
        return None
    return value / 100.0 if abs(value) > 1 else value


def _yes_no(raw: str) -> bool | None:
    t = str(raw).strip().lower()
    if t in ("yes", "ja", "1", "true"):
        return True
    if t in ("no", "nein", "0", "false"):
        return False
    return None


def _snapshot_from_name(name: str) -> str | None:
    m = re.match(r"dashboard_(\d{8})_(\d{6})_", name)
    if not m:
        return None
    d, t = m.group(1), m.group(2)
    return f"{d[0:4]}-{d[4:6]}-{d[6:8]}T{t[0:2]}:{t[2:4]}:{t[4:6]}"


def _newest_values_csv() -> Path:
    files = sorted(ARCHIVE_DIR.glob("*_values.csv"))
    if not files:
        raise FileNotFoundError(f"No *_values.csv in {ARCHIVE_DIR}")
    return files[-1]


def _pad_row(row: list[str], width: int) -> list[str]:
    if len(row) >= width:
        return row
    return row + [""] * (width - len(row))


def _cached_legend() -> tuple[dict, dict]:
    try:
        prev = json.loads(DASHBOARD_JSON.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}, {}
    return dict(prev.get("legend") or {}), dict(prev.get("legend_config") or {})


def export_csv(path: Path) -> dict:
    from scripts.dashboard_sheet_fetch import (
        attach_sheet_matrices,
        ensure_members_from_base,
        enrich_dashboard_thp,
        finalize_dashboard_payload,
        legend_from_config,
        parse_dashboard_rows,
    )

    with path.open(newline="", encoding="utf-8") as fh:
        values = list(csv.reader(fh))
    core = parse_dashboard_rows(values)
    try:
        leg, leg_cfg = legend_from_config()
    except Exception as exc:
        # CSV-Fallback läuft meist wegen Sheet-429 — Legende nicht erneut live lesen.
        print(f"Legend from Sheet skipped ({exc}); using cached dashboard.json", file=sys.stderr)
        DEGRADED.append(f"legend: {exc}")
        leg, leg_cfg = _cached_legend()
    if leg:
        core["legend"] = leg
        core["legend_config"] = leg_cfg
    ensure_members_from_base(core)
    try:
        from src.analyze.base import get_or_create_worksheet

        thp_vals = get_or_create_worksheet("THP").get_all_values()
        enrich_dashboard_thp(core["members"], thp_values=thp_vals)
    except Exception as exc:
        print(f"THP enrich skipped ({exc})", file=sys.stderr)
    payload = finalize_dashboard_payload(
        {
            **core,
            "source_file": path.name,
            "snapshot": _snapshot_from_name(path.name),
            "sheets": None,
        }
    )
    attach_sheet_matrices(payload)
    return payload


def _build_payload(*, use_sheet: bool = True) -> tuple[dict, str]:
    from scripts.dashboard_sheet_fetch import fetch_all_tabs, load_links_config, stamp_payload

    links = load_links_config()
    if use_sheet:
        try:
            payload = fetch_all_tabs()
            payload = stamp_payload(payload, source="google_sheets")
            payload["source_file"] = "DawN - Base + Tabs (live)"
            payload["snapshot"] = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S")
            payload["links"] = links
            return payload, "sheet"
        except Exception as exc:
            print(f"Sheet export failed ({exc}), falling back to CSV archive", file=sys.stderr)
            DEGRADED.append(f"sheet: {exc}")

    src = _newest_values_csv()
    payload = export_csv(src)
    now_utc = datetime.now(timezone.utc)
    payload["generated_at"] = now_utc.strftime("%Y-%m-%dT%H:%M:%SZ")
    payload["stand_berlin"] = now_utc.astimezone(ZoneInfo("Europe/Berlin")).strftime(
        "%d.%m.%Y, %H:%M"
    )
    payload["source"] = "archives/dashboard"
    payload["links"] = links
    return payload, "csv"


def _parse_activity_cell(raw: str) -> float | None:
    text = str(raw or "").strip().replace("%", "").replace(" ", "").replace(",", ".")
    if not text:
        return None
    try:
        value = float(text)
    except ValueError:
        return None
    if value > 1:
        value /= 100.0
    if value < 0:
        return None
    return min(value, 1.0)


def _avg_activity_from_values_csv(path: Path) -> tuple[float | None, int]:
    with path.open(newline="", encoding="utf-8") as fh:
        rows = list(csv.reader(fh))
    if len(rows) < 2:
        return None, 0
    header = [c.strip() for c in rows[0]]
    try:
        act_i = header.index("Activity")
    except ValueError:
        return None, 0
    active_i = header.index("Active") if "Active" in header else None
    vals: list[float] = []
    for row in rows[1:]:
        if len(row) <= act_i:
            continue
        if active_i is not None:
            flag = str(row[active_i]).strip().lower() if len(row) > active_i else ""
            if flag not in ("1", "true", "yes", "ja"):
                continue
        parsed = _parse_activity_cell(row[act_i])
        if parsed is not None:
            vals.append(parsed)
    if not vals:
        return None, 0
    return sum(vals) / len(vals), len(vals)


def build_activity_trend(*, live_avg: float | None = None, live_n: int = 0) -> list[dict]:
    """Ø Activity (Active) pro Archiv-Tag + optionaler Live-Punkt (lokal, kein Sheet)."""
    by_date: dict[str, dict] = {}
    for path in sorted(ARCHIVE_DIR.glob("dashboard_*_values.csv")):
        m = re.match(r"dashboard_(\d{8})_", path.name)
        if not m:
            continue
        stamp = m.group(1)
        date = f"{stamp[0:4]}-{stamp[4:6]}-{stamp[6:8]}"
        avg, n = _avg_activity_from_values_csv(path)
        if avg is None:
            continue
        # Letzter Snapshot des Tages gewinnt (meist vollständiger).
        by_date[date] = {
            "date": date,
            "avg": round(avg, 4),
            "n": n,
            "source": "archive",
        }
    today = _game_date_berlin().isoformat()
    if live_avg is not None:
        by_date[today] = {
            "date": today,
            "avg": round(float(live_avg), 4),
            "n": int(live_n) if live_n else 0,
            "source": "live",
        }
    points = [by_date[k] for k in sorted(by_date)]
    return points[-45:]


def attach_activity_trend(payload: dict) -> None:
    members = payload.get("members") or []
    active_vals = [
        float(m["activity"])
        for m in members
        if m.get("active") and isinstance(m.get("activity"), (int, float))
    ]
    live_avg = sum(active_vals) / len(active_vals) if active_vals else None
    payload["activity_trend"] = build_activity_trend(
        live_avg=live_avg,
        live_n=len(active_vals),
    )


def main() -> int:
    use_sheet = "--csv-only" not in sys.argv
    try:
        payload, mode = _build_payload(use_sheet=use_sheet)
    except (FileNotFoundError, ValueError) as exc:
        print(exc, file=sys.stderr)
        return 1

    sync_vs_weeks_from_important_links()
    merge_vs_weeks_into_payload(payload)
    attach_activity_trend(payload)
    try:
        from src.analyze.presence import ROSTER_ERRORS, build_presence_dashboard_block

        payload["presence"] = build_presence_dashboard_block()
        DEGRADED.extend(f"presence roster: {e}" for e in ROSTER_ERRORS)
    except Exception as exc:
        print(f"presence block skipped ({exc})", file=sys.stderr)
        DEGRADED.append(f"presence: {exc}")
        payload["presence"] = None

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    DASHBOARD_JSON.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    links_only = payload.get("links") or {}
    LINKS_JSON.write_text(
        json.dumps(links_only, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    n = payload["summary"]["members_total"]
    tabs = []
    if payload.get("sheets"):
        tabs = [k for k, v in payload["sheets"].items() if v and k != "dashboard_tab"]
    print(
        f"Wrote {DASHBOARD_JSON} ({n} members, mode={mode}"
        + (f", extras: {', '.join(tabs)}" if tabs else "")
        + f") and {LINKS_JSON.name}"
    )
    if DEGRADED:
        print(f"EXPORT DEGRADED: {'; '.join(DEGRADED)[:400]}", file=sys.stderr)
        return EXIT_DEGRADED
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
