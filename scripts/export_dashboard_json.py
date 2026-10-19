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


def _game_date_berlin():
    now = datetime.now(ZoneInfo("Europe/Berlin"))
    reset = 4 if now.dst() else 3
    if now.hour < reset:
        return (now - timedelta(days=1)).date()
    return now.date()


def _format_de_points(value: int) -> str:
    return f"{value:,}".replace(",", ".")


def sync_vs_weeks_from_important_links() -> None:
    """Mirror remote vsWeeks into local file (Pi Analyze prefers local copy)."""
    import urllib.error
    import urllib.request

    try:
        with urllib.request.urlopen(IMPORTANT_LINKS_CONFIG_URL, timeout=20) as resp:
            cfg = json.loads(resp.read().decode())
    except (OSError, urllib.error.URLError, json.JSONDecodeError) as exc:
        print(f"vs_weeks remote sync skipped ({exc})", file=sys.stderr)
        return
    weeks = cfg.get("vsWeeks")
    if not isinstance(weeks, list) or not weeks:
        return
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    VS_WEEKS_JSON.write_text(
        json.dumps({"vsWeeks": weeks}, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


def merge_vs_weeks_into_payload(payload: dict) -> None:
    """Attach vs_weeks.json and overlay meta for the current ISO week."""
    if not VS_WEEKS_JSON.is_file():
        return
    try:
        cfg = json.loads(VS_WEEKS_JSON.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        print(f"vs_weeks.json skipped ({exc})", file=sys.stderr)
        return
    weeks = cfg.get("vsWeeks") or []
    if not weeks:
        return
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
    if not found:
        return
    mode = str(found.get("mode") or "push").strip().lower()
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
        elevated = _push_elevated_min(found.get("max"))
        effective = elevated or VS_DAILY_MIN
        meta["VSWeekMin"] = _format_de_points(effective)
    else:
        meta["VSWeekMin"] = _format_de_points(VS_SAVE_MIN)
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
    leg, leg_cfg = legend_from_config()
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


def main() -> int:
    use_sheet = "--csv-only" not in sys.argv
    try:
        payload, mode = _build_payload(use_sheet=use_sheet)
    except (FileNotFoundError, ValueError) as exc:
        print(exc, file=sys.stderr)
        return 1

    sync_vs_weeks_from_important_links()
    merge_vs_weeks_into_payload(payload)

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
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
