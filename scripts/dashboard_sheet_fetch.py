"""Fetch Google Sheet tabs for dawn-dashboard JSON export (no secrets in output)."""

from __future__ import annotations

import re
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.export_dashboard_json import (  # noqa: E402
    LEGEND_KEY_BY_LABEL,
    _name_key,
    _parse_donations,
    _parse_kills_pct,
    _parse_percent,
    _parse_points,
    _parse_thp,
    _yes_no,
)
from src.analyze.activity import (  # noqa: E402
    LEGEND_ITEMS,
    VS_DAILY_MIN,
    VS_SAVE_MIN,
    _legend_key_for_label,
    _ratio,
    activity_kpi,
    compute_vs_flags,
    load_activity_inputs,
    load_vs_week,
    load_config_rows,
    season_activity,
)
from src.analyze.season_contributions import SEASON_CATEGORIES  # noqa: E402
from src.analyze.base import (  # noqa: E402
    MEMBER_ACTIVE_COL,
    MEMBER_NAME_COL,
    MEMBER_ROLE_COL,
    MEMBERS_TAB,
    _resolve_correction_chain,
    get_or_create_worksheet,
    get_spreadsheet,
    latin_homoglyph_name_key,
    load_name_corrections,
    name_key,
    read_members_base,
    sheet_name_key,
)

RECENT_MATRIX_COLS = 8
BERLIN = ZoneInfo("Europe/Berlin")


def _member_display_map() -> dict[str, str]:
    """Lookup name_key / sheet_name_key → UTF-8-Anzeigename aus DawN - Base (+ Corrections)."""
    corrections = load_name_corrections()
    names, _, _ = read_members_base()
    out: dict[str, str] = {}
    def _put(key: str, display: str) -> None:
        if not key or not display:
            return
        prev = out.get(key)
        if not prev or len(display) >= len(prev):
            out[key] = display

    for raw in names:
        display = _resolve_correction_chain(raw, corrections)
        for key in {
            name_key(raw),
            name_key(display),
            sheet_name_key(raw),
            sheet_name_key(display),
            latin_homoglyph_name_key(raw),
            latin_homoglyph_name_key(display),
        }:
            _put(key, display)
    for ocr, correct in corrections.items():
        canon = _resolve_correction_chain(correct, corrections)
        for key in {
            name_key(ocr),
            sheet_name_key(ocr),
            name_key(correct),
            sheet_name_key(correct),
            latin_homoglyph_name_key(ocr),
            latin_homoglyph_name_key(correct),
        }:
            _put(key, canon)
    return out


def _resolve_display_name(raw: str, display_map: dict[str, str]) -> str:
    text = str(raw or "").strip()
    if not text or text.startswith("="):
        return text
    for key in (name_key(text), sheet_name_key(text)):
        if key and key in display_map:
            return display_map[key]
    return text


def _patch_name_fields(obj: dict, display_map: dict[str, str]) -> None:
    if "name" in obj and obj["name"]:
        obj["name"] = _resolve_display_name(obj["name"], display_map)


def apply_roster_display_names(payload: dict) -> None:
    """Ersetzt OCR-/Key-Müll durch kanonische Sheet-Namen (UTF-8) im Export."""
    display_map = _member_display_map()
    if not display_map:
        return
    for member in payload.get("members") or []:
        _patch_name_fields(member, display_map)
        for nest in ("ds_master", "cs_master"):
            block = member.get(nest)
            if isinstance(block, dict):
                _patch_name_fields(block, display_map)
    sheets = payload.get("sheets") or {}
    for block in sheets.values():
        if not isinstance(block, dict):
            continue
        for key in ("rows", "players", "members"):
            items = block.get(key)
            if not isinstance(items, list):
                continue
            for row in items:
                if isinstance(row, dict):
                    _patch_name_fields(row, display_map)
VS_COMPARE_DAY_HEADER = ("Date", "DawN", "Opponent")
VS_COMPARE_PLAYER_HEADER = ("Name", "Necessary", "Unnecessary", "Verdict")

CS_DS_MASTER_COLUMNS = [
    "Name",
    "Role",
    "THP",
    "Preferred Team",
    "Preferred Slot",
    "Request",
    "Registered",
    "Played",
    "Comment",
]


def _cell_int(raw: str) -> int | None:
    text = str(raw).strip()
    if not text:
        return None
    digits = "".join(c for c in text if c.isdigit() or c in "+-")
    if not digits or digits in ("+", "-"):
        return None
    try:
        return int(digits.replace(".", "").replace(",", ""))
    except ValueError:
        return None


def _iso_date_label(label: str) -> bool:
    return bool(re.match(r"^\d{4}-\d{2}-\d{2}$", str(label).strip()))


def _kw_label(label: str) -> bool:
    return bool(re.match(r"^\d{4}-KW\d{2}$", str(label).strip(), re.I))


def _last_thp_from_row(row: list[str], kw_col_indices: list[int]) -> tuple[int | None, str]:
    """Letzter nicht-leerer THP-Wert in einer THP-Zeile (neueste KW zuerst)."""
    for col in reversed(kw_col_indices):
        raw = row[col].strip() if len(row) > col else ""
        if not raw:
            continue
        parsed = _parse_thp(raw)
        if parsed is not None and parsed > 0:
            return parsed, raw
    return None, ""


def _thp_lookup_map(thp_values: list[list[str]]) -> dict[str, tuple[int, str, str]]:
    if not thp_values or len(thp_values) < 2:
        return {}
    headers = thp_values[0]
    kw_cols: list[int] = []
    for i, h in enumerate(headers):
        if re.match(r"^\s*KW\s*\d+\s*$", str(h or ""), re.I):
            kw_cols.append(i)
    if not kw_cols:
        kw_cols = list(range(2, len(headers)))
    out: dict[str, tuple[int, str, str]] = {}
    for row in thp_values[1:]:
        display_name = row[1].strip() if len(row) > 1 else ""
        if not display_name:
            continue
        parsed, raw = _last_thp_from_row(row, kw_cols)
        if parsed is None:
            continue
        entry = (parsed, raw, display_name)
        for key in {name_key(display_name), sheet_name_key(display_name)}:
            if key:
                out[key] = entry
    return out


def _format_de_int(value: int) -> str:
    return f"{value:,}".replace(",", ".")


def _format_kpi_display(score: float) -> str:
    return f"{score * 100:.1f}%".replace(".", ",")


def _kills_wow_by_key() -> dict[str, dict]:
    """Kill stand + week-over-week Δ for UI and activity_kpi.

    Kills only rise (or stay flat). With one KW column there is no Δ yet.
    Steepness = how large the positive Δ is vs. alliance max Δ (flach/mittel/steil).
    """
    ws = get_or_create_worksheet("Kills")
    values = ws.get_all_values()
    if len(values) < 2:
        return {}
    header = values[0]
    raw: list[tuple[str, int, int | None]] = []
    for row in values[1:]:
        name = str(row[0]).strip() if row else ""
        if not name or name.startswith("="):
            continue
        pk = name_key(name)
        if not pk:
            continue
        cells = [_cell_int(row[i]) if i < len(row) else None
                 for i in range(1, len(header)) if str(header[i]).strip()]
        nums = [v for v in cells if v is not None]
        if not nums:
            continue
        latest = nums[-1]
        # Same rule as activity.weekly_kill_gain: both weeks must be read.
        if len(cells) < 2 or cells[-1] is None or not cells[-2]:
            raw.append((pk, latest, None))
            continue
        previous = cells[-2]
        # Kill totals do not shrink — clamp negative OCR noise to 0 gain.
        delta = max(latest - previous, 0) if previous >= 0 else None
        raw.append((pk, latest, delta))

    max_delta = max((d for _pk, _abs, d in raw if d is not None and d > 0), default=0)

    out: dict[str, dict] = {}
    for pk, absolute, delta in raw:
        if delta is None:
            out[pk] = {
                "display": _format_de_int(absolute),
                "pct": None,
                "absolute": absolute,
                "delta": None,
                "trend": "unknown",
                "steep": None,
            }
            continue
        prev = absolute - delta
        pct_frac = (delta / prev) if prev > 0 else None
        if delta <= 0:
            trend = "flat"
            steep = "flat"
        else:
            trend = "up"
            if max_delta <= 0:
                steep = "mild"
            else:
                ratio = delta / max_delta
                if ratio >= 0.66:
                    steep = "steep"
                elif ratio >= 0.33:
                    steep = "mild"
                else:
                    steep = "flat"
        out[pk] = {
            "display": f"+{_format_de_int(delta)}" if delta > 0 else "±0",
            "pct": pct_frac,
            "absolute": absolute,
            "delta": delta,
            "trend": trend,
            "steep": steep,
        }
    return out


def _t1_latest_by_key() -> dict[str, str]:
    ws = get_or_create_worksheet("T1 - Squad")
    values = ws.get_all_values()
    if len(values) < 2:
        return {}
    header = values[0]
    col_idx = None
    for i in range(len(header) - 1, 1, -1):
        if str(header[i]).strip():
            col_idx = i
            break
    if col_idx is None:
        return {}
    out: dict[str, str] = {}
    for row in values[1:]:
        name = str(row[0]).strip() if row else ""
        if not name:
            continue
        raw = str(row[col_idx]).strip() if len(row) > col_idx else ""
        if not raw:
            continue
        for key in (name_key(name), sheet_name_key(name)):
            if key:
                out[key] = raw.replace(".", ",")
    return out


def _vs_meta_from_sheet() -> dict[str, str]:
    headers = get_or_create_worksheet("VS").row_values(1)
    meta: dict[str, str] = {}
    if len(headers) > 3:
        last = str(headers[3]).strip()
        if _iso_date_label(last):
            meta["VSLastDate"] = last
    return meta


def _attach_season_cats(members: list[dict], inputs: dict) -> None:
    """Per-member Latest + ratio for the four Season contribution tabs."""
    season_latest = inputs.get("season_latest") or {}
    season_max = inputs.get("season_max") or {}
    season_weights = inputs.get("season_weights") or {}
    matched = 0
    for member in members:
        name = str(member.get("name") or "").strip()
        pk = name_key(name) if name else ""
        cats: dict[str, dict] = {}
        any_pts = False
        for cat in SEASON_CATEGORIES:
            tab = cat["tab"]
            key = cat["key"]
            pts = int(season_latest.get(tab, {}).get(pk, 0) or 0) if pk else 0
            mx = int(season_max.get(tab, 0) or 0)
            ratio = _ratio(pts, mx)
            if pts > 0:
                any_pts = True
            cats[key] = {
                "label": cat["label"],
                "tab": tab,
                "pts": pts if pts > 0 else None,
                "pct": ratio if mx > 0 else None,
                "weight": float(season_weights.get(tab, cat["weight"])),
            }
        member["season_cats"] = cats
        if any_pts:
            matched += 1
    if members:
        print(
            f"attach_season_cats: {matched}/{len(members)} members with Season points",
            file=sys.stderr,
        )


def attach_season_cats_to_members(payload: dict, inputs: dict | None = None) -> None:
    """Join Season category Latest/ratio onto each member (mutates)."""
    members = payload.get("members") or []
    if not members:
        return
    if inputs is None:
        try:
            inputs = load_activity_inputs()
        except Exception as exc:
            print(f"attach_season_cats skipped ({exc})", file=sys.stderr)
            return
    _attach_season_cats(members, inputs)


def enrich_members_kpis(members: list[dict]) -> dict[str, str]:
    """Activity/Season/VS-Flags und Hilfsmetriken aus Tabs + Config (ohne Dashboard-Sheet)."""
    inputs = load_activity_inputs()
    vs_flags = compute_vs_flags()
    kills_wow = _kills_wow_by_key()
    t1_map = _t1_latest_by_key()
    donations_map = inputs["donations"]

    for member in members:
        name = str(member.get("name") or "").strip()
        if not name:
            continue
        role = str(member.get("role") or "").strip()
        pk = name_key(name)
        sk = sheet_name_key(name)

        act = activity_kpi(role, name, inputs)
        season = season_activity(role, name, inputs)
        member["activity"] = act
        member["season_activity"] = season
        member["activity_display"] = _format_kpi_display(act)
        member["season_display"] = _format_kpi_display(season)
        member["vs_flag"] = vs_flags.get(pk, "")

        don = donations_map.get(pk, 0)
        member["donations"] = int(don) if don else 0

        wow = kills_wow.get(pk)
        if wow:
            member["kills"] = wow["display"]
            member["kills_pct"] = wow.get("pct")
            member["kills_abs"] = wow.get("absolute")
            member["kills_delta"] = wow.get("delta")
            member["kills_trend"] = wow.get("trend")
            member["kills_steep"] = wow.get("steep")

        t1 = t1_map.get(pk) or t1_map.get(sk)
        if t1:
            member["t1"] = t1

        trial = member.get("generals_trial") or {}
        level = str(trial.get("level") or "").strip()
        if level:
            member["events"] = level

    _attach_season_cats(members, inputs)

    meta = _vs_meta_from_sheet()
    vs_week = load_vs_week()
    mode = str(vs_week.get("mode") or "push").strip().lower()
    meta["VSWeekMode"] = mode
    if vs_week.get("found"):
        meta["VSWeekYear"] = str(vs_week.get("year", ""))
        meta["VSWeekNumber"] = str(vs_week.get("week", ""))
    meta.pop("VSWeekOutlierMax", None)
    if mode == "push":
        eff = int(vs_week.get("elevated_min") or VS_DAILY_MIN)
        meta["VSWeekMin"] = _format_de_int(eff)
    else:
        meta["VSWeekMin"] = (
            f"MO–DO {_format_de_int(VS_SAVE_MIN)} · FR–SA OFFEN"
        )
    return meta


def _parse_master_row(row: list[str]) -> dict | None:
    name = str(row[0]).strip() if row else ""
    if not name or name.startswith("="):
        return None
    padded = row + [""] * 9
    thp_val = _parse_thp(str(padded[2]).strip())
    thp_raw = str(padded[2]).strip()
    return {
        "name": name,
        "role": str(padded[1]).strip(),
        "thp": thp_val,
        "thp_display": thp_raw or (_format_de_int(thp_val) if thp_val else ""),
        "preferred_team": str(padded[3]).strip(),
        "preferred_slot": str(padded[4]).strip(),
        "request": str(padded[5]).strip(),
        "registered": _yes_no(str(padded[6])),
        "registered_display": str(padded[6]).strip(),
        "played": _yes_no(str(padded[7])),
        "played_display": str(padded[7]).strip(),
        "comment": str(padded[8]).strip(),
    }


def parse_cs_ds_master(values: list[list[str]]) -> dict | None:
    if not values or len(values) < 2:
        return None
    rows: list[dict] = []
    for row in values[1:]:
        parsed = _parse_master_row(row)
        if parsed:
            rows.append(parsed)
    if not rows:
        return None
    return {"columns": CS_DS_MASTER_COLUMNS, "rows": rows}


def parse_events_tab(values: list[list[str]]) -> dict | None:
    if not values or len(values) < 2:
        return None
    catalog: list[dict] = []
    members: list[dict] = []
    for row in values[1:]:
        if row and str(row[0]).strip():
            catalog.append(
                {
                    "name": str(row[0]).strip(),
                    "level": str(row[1]).strip() if len(row) > 1 else "",
                    "result": str(row[2]).strip() if len(row) > 2 else "",
                    "max_participation": str(row[3]).strip() if len(row) > 3 else "",
                    "notes": str(row[4]).strip() if len(row) > 4 else "",
                }
            )
        if len(row) > 7 and str(row[7]).strip():
            members.append(
                {
                    "name": str(row[7]).strip(),
                    "difficulty": str(row[8]).strip() if len(row) > 8 else "",
                    "trial_level": str(row[9]).strip() if len(row) > 9 else "",
                    "damage": str(row[10]).strip() if len(row) > 10 else "",
                }
            )
    if not catalog and not members:
        return None
    return {
        "catalog": catalog,
        "members": members,
        "member_columns": [
            "Name",
            "Difficulty",
            "Generals Trial Level",
            "Damage",
        ],
    }


def _rows_by_name_keys(rows: list[dict]) -> dict[str, dict]:
    out: dict[str, dict] = {}
    for row in rows:
        for key in (name_key(row["name"]), sheet_name_key(row["name"])):
            if key:
                out[key] = row
    return out


def enrich_members_cs_ds_events(
    members: list[dict],
    *,
    ds_rows: list[dict],
    cs_rows: list[dict],
    events_members: list[dict],
) -> None:
    ds_map = _rows_by_name_keys(ds_rows)
    cs_map = _rows_by_name_keys(cs_rows)
    ev_map = _rows_by_name_keys(events_members)

    for member in members:
        name = member.get("name") or ""
        ds = ds_map.get(name_key(name)) or ds_map.get(sheet_name_key(name))
        cs = cs_map.get(name_key(name)) or cs_map.get(sheet_name_key(name))
        ev = ev_map.get(name_key(name)) or ev_map.get(sheet_name_key(name))

        if ds:
            member["ds_master"] = ds
            if member.get("ds") is None and ds.get("registered") is not None:
                member["ds"] = ds["registered"]
            if not member.get("thp") and ds.get("thp"):
                member["thp"] = ds["thp"]
                if not str(member.get("thp_display") or "").strip():
                    member["thp_display"] = ds.get("thp_display") or ""

        if cs:
            member["cs_master"] = cs
            if member.get("cs") is None and cs.get("registered") is not None:
                member["cs"] = cs["registered"]

        if ev:
            member["generals_trial"] = {
                "difficulty": ev.get("difficulty") or "",
                "level": ev.get("trial_level") or "",
                "damage": ev.get("damage") or "",
            }


def _event_summary(members: list[dict]) -> dict[str, int]:
    def _count(flag: str) -> int:
        return sum(1 for m in members if m.get(flag) is True)

    return {
        "ds_registered": _count("ds"),
        "cs_registered": _count("cs"),
        "ds_played": sum(
            1
            for m in members
            if (m.get("ds_master") or {}).get("played") is True
        ),
        "cs_played": sum(
            1
            for m in members
            if (m.get("cs_master") or {}).get("played") is True
        ),
        "generals_trial_rows": sum(1 for m in members if m.get("generals_trial")),
    }


def enrich_dashboard_thp(
    members: list[dict],
    *,
    thp_values: list[list[str]] | None = None,
    formatted_thp_col: list[list[str]] | None = None,
) -> None:
    """THP aus THP-Tab + formatierte Dashboard-Spalte E (UTF-8, name_key/sheet_name_key)."""
    thp_map = _thp_lookup_map(thp_values or [])
    for i, member in enumerate(members):
        if formatted_thp_col and i < len(formatted_thp_col):
            disp = str(formatted_thp_col[i][0] if formatted_thp_col[i] else "").strip()
            if disp:
                member["thp_display"] = disp
                if member.get("thp") is None:
                    member["thp"] = _parse_thp(disp)
        if member.get("thp"):
            continue
        name = member.get("name") or ""
        hit = thp_map.get(name_key(name)) or thp_map.get(sheet_name_key(name))
        if not hit:
            continue
        parsed, raw, _canon = hit
        member["thp"] = parsed
        if not str(member.get("thp_display") or "").strip():
            member["thp_display"] = raw


def parse_dashboard_rows(values: list[list[str]]) -> dict:
    legend: dict[str, str] = {}
    legend_config: dict[str, float | int] = {}
    sheet_meta: dict[str, str] = {}
    members: list[dict] = []

    for row in values:
        padded = row + [""] * max(0, 17 - len(row))
        legend_label = padded[13].strip()
        if legend_label and legend_label.lower() not in ("legend", "value"):
            legend[legend_label] = padded[14].strip()
            key = LEGEND_KEY_BY_LABEL.get(_name_key(legend_label))
            if key:
                kind = "percent" if "weight" in key or key.startswith("season_") else "points"
                if kind == "percent":
                    parsed = _parse_percent(padded[14])
                    if parsed is not None:
                        legend_config[key] = parsed
                else:
                    parsed = _parse_points(padded[14])
                    if parsed is not None:
                        legend_config[key] = parsed
            meta_key = padded[15].strip()
            if meta_key:
                sheet_meta[meta_key] = padded[16].strip()

        name = padded[1].strip()
        if not name or padded[0].strip().lower() == "role":
            continue

        activity_pct = _parse_percent(padded[11])
        season_pct = _parse_percent(padded[10])
        members.append(
            {
                "role": padded[0].strip(),
                "name": name,
                "active": padded[2].strip() in ("1", "true", "True"),
                "t1": padded[3].strip(),
                "thp": _parse_thp(padded[4]),
                "thp_display": padded[4].strip(),
                "donations": _parse_donations(padded[5]),
                "kills": padded[6].strip(),
                "kills_pct": _parse_kills_pct(padded[6]),
                "events": padded[7].strip(),
                "ds": _yes_no(padded[8]),
                "cs": _yes_no(padded[9]),
                "season_activity": season_pct,
                "season_display": padded[10].strip(),
                "activity": activity_pct,
                "activity_display": padded[11].strip(),
                "vs_flag": padded[12].strip(),
            }
        )

    for r in values:
        if len(r) >= 2 and r[0].strip() == "Legend":
            continue
        if len(r) >= 17 and r[15].strip() and not r[13].strip():
            sheet_meta[r[15].strip()] = r[16].strip()

    active = sum(1 for m in members if m["active"])
    with_activity = [m["activity"] for m in members if m["activity"] is not None]
    avg_activity = sum(with_activity) / max(len(with_activity), 1)
    vs_ok = sum(1 for m in members if m["vs_flag"] == "OK")
    vs_warn = sum(
        1
        for m in members
        if m["vs_flag"] and m["vs_flag"] != "OK" and "below" not in m["vs_flag"].lower()
    )
    vs_below = sum(1 for m in members if "below" in m["vs_flag"].lower())

    meta_out = dict(sheet_meta)
    if meta_out.get("VSLastDate"):
        iso = _sheet_serial_to_iso(meta_out["VSLastDate"])
        if iso:
            meta_out["VSLastDate"] = iso

    return {
        "legend": legend,
        "legend_config": legend_config,
        "meta": meta_out,
        "members": members,
        "summary": {
            "members_total": len(members),
            "members_active": active,
            "activity_avg": round(avg_activity, 4),
            "vs_ok": vs_ok,
            "vs_other": vs_warn,
            "vs_below_quota": vs_below,
        },
    }


def parse_name_matrix(
    values: list[list[str]],
    *,
    recent: int = RECENT_MATRIX_COLS,
    date_filter=None,
) -> dict | None:
    if not values or len(values) < 2:
        return None
    header = [c.strip() for c in values[0]]
    if not header or header[0].lower() != "name":
        return None

    col_labels = header[1:]
    if date_filter:
        indices = [i for i, lab in enumerate(col_labels) if date_filter(lab)]
    else:
        indices = list(range(len(col_labels)))

    if recent and len(indices) > recent:
        indices = indices[-recent:]

    selected_labels = [col_labels[i] for i in indices]
    rows_out: list[dict] = []
    for row in values[1:]:
        if not row or not str(row[0]).strip():
            continue
        name = str(row[0]).strip()
        if name.startswith("="):
            continue
        cells: dict[str, int | None] = {}
        for idx, lab in zip(indices, selected_labels):
            val_raw = row[idx + 1] if len(row) > idx + 1 else ""
            cells[lab] = _cell_int(val_raw)
        rows_out.append({"name": name, "values": cells})

    rows_out = _dedupe_matrix_rows(rows_out)
    return {"columns": selected_labels, "rows": rows_out}


def _merge_matrix_row(primary: dict, other: dict, canon_name: str) -> dict:
    merged = dict(primary)
    merged["name"] = _prefer_display_name(
        str(merged.get("name") or ""),
        _prefer_display_name(canon_name, str(other.get("name") or "")),
    )
    for field in ("latest", "weekly_avg"):
        a, b = merged.get(field), other.get(field)
        if a is None:
            merged[field] = b
        elif b is not None:
            merged[field] = max(int(a), int(b))
    vals = dict(merged.get("values") or {})
    for lab, raw in (other.get("values") or {}).items():
        if raw is None:
            continue
        prev = vals.get(lab)
        if prev is None:
            vals[lab] = raw
        else:
            vals[lab] = max(int(prev), int(raw))
    merged["values"] = vals
    return merged


def _dedupe_matrix_rows(rows: list[dict]) -> list[dict]:
    corrections = load_name_corrections()
    by_key: dict[str, dict] = {}
    order: list[str] = []
    for row in rows:
        raw = str(row.get("name") or "").strip()
        if not raw:
            continue
        canon = _resolve_correction_chain(raw, corrections)
        key = _roster_dedupe_key(raw, corrections)
        if not key:
            continue
        if key not in by_key:
            by_key[key] = dict(row)
            by_key[key]["name"] = _prefer_display_name(canon, raw)
            order.append(key)
        else:
            by_key[key] = _merge_matrix_row(by_key[key], row, canon)
    return [by_key[k] for k in order]


def parse_vs_sheet(values: list[list[str]], recent_days: int = 7) -> dict | None:
    if not values:
        return None
    header = [c.strip() for c in values[0]]
    if len(header) < 4:
        return parse_name_matrix(values, recent=recent_days)
    date_cols = [(i, lab) for i, lab in enumerate(header) if _iso_date_label(lab)]
    if not date_cols:
        return parse_name_matrix(values, recent=recent_days)
    if len(date_cols) > recent_days:
        # VS-Tab: neueste Tage stehen links (Index 3+); nicht die ältesten Spalten am Ende.
        date_cols = sorted(
            date_cols,
            key=lambda pair: pair[1],
            reverse=True,
        )[:recent_days]
        date_cols.sort(key=lambda pair: pair[0])
    indices = [i for i, _ in date_cols]
    labels = [lab for _, lab in date_cols]
    rows_out: list[dict] = []
    for row in values[1:]:
        if not row or not str(row[0]).strip():
            continue
        name = str(row[0]).strip()
        if name.startswith("="):
            continue
        latest = _cell_int(row[1]) if len(row) > 1 else None
        weekly_avg = _cell_int(row[2]) if len(row) > 2 else None
        cells: dict[str, int | None] = {}
        for idx, lab in zip(indices, labels):
            val_raw = row[idx] if len(row) > idx else ""
            cells[lab] = _cell_int(val_raw)
        rows_out.append(
            {
                "name": name,
                "latest": latest,
                "weekly_avg": weekly_avg,
                "values": cells,
            }
        )
    rows_out = _dedupe_matrix_rows(rows_out)
    return {
        "columns": labels,
        "summary_columns": ["Latest", "Weekly Avg"],
        "rows": rows_out,
    }


def parse_vs_compare(values: list[list[str]]) -> dict | None:
    day_start = None
    player_start = None
    for i, row in enumerate(values):
        cells = [str(c).strip() for c in row]
        if len(cells) >= 3 and cells[0] == VS_COMPARE_DAY_HEADER[0] and cells[1] == VS_COMPARE_DAY_HEADER[1]:
            day_start = i + 1
        if len(cells) >= 4 and cells[:4] == list(VS_COMPARE_PLAYER_HEADER):
            player_start = i + 1
            player_dates = cells[4:]
            break
    else:
        player_dates = []

    days: list[dict] = []
    if day_start is not None:
        for row in values[day_start:]:
            if not row or not str(row[0]).strip():
                break
            label = str(row[0]).strip()
            if not _iso_date_label(label):
                break
            days.append(
                {
                    "date": label,
                    "dawn": _cell_int(row[1]) if len(row) > 1 else None,
                    "opponent": _cell_int(row[2]) if len(row) > 2 else None,
                    "delta": _cell_int(row[3]) if len(row) > 3 else None,
                    "result": str(row[4]).strip() if len(row) > 4 else "",
                    "necessary": _cell_int(row[5]) if len(row) > 5 else None,
                    "unnecessary": _cell_int(row[6]) if len(row) > 6 else None,
                    "shortfall": _cell_int(row[7]) if len(row) > 7 else None,
                    "dawn_count": _cell_int(row[8]) if len(row) > 8 else None,
                    "opp_count": _cell_int(row[9]) if len(row) > 9 else None,
                }
            )

    players: list[dict] = []
    if player_start is not None:
        for row in values[player_start:]:
            if not row or not str(row[0]).strip():
                continue
            name = str(row[0]).strip()
            if name.startswith("="):
                continue
            day_vals: dict[str, int | None] = {}
            for j, d in enumerate(player_dates):
                col = 4 + j
                day_vals[d] = _cell_int(row[col]) if len(row) > col else None
            players.append(
                {
                    "name": name,
                    "necessary": _cell_int(row[1]) if len(row) > 1 else None,
                    "unnecessary": _cell_int(row[2]) if len(row) > 2 else None,
                    "verdict": str(row[3]).strip() if len(row) > 3 else "",
                    "daily_scores": day_vals,
                }
            )

    return {"days": days, "player_dates": player_dates, "players": players}


def parse_missing_entries(values: list[list[str]]) -> dict | None:
    if not values or len(values) < 2:
        return None
    headers = [str(c).strip() for c in values[0][:3]]
    counts = [_cell_int(values[1][i]) if len(values[1]) > i else None for i in range(3)]
    by_tab = {headers[i]: counts[i] for i in range(min(len(headers), len(counts)))}
    total = sum(c for c in counts if c is not None)
    return {"by_tab": by_tab, "total": total}


def parse_ocr_issues_summary(values: list[list[str]]) -> dict | None:
    if not values or len(values) < 2:
        return None
    by_status: dict[str, int] = {}
    no_match = 0
    for row in values[1:]:
        if len(row) < 2:
            continue
        status = str(row[1]).strip()
        if not status:
            continue
        by_status[status.split()[0] if status.startswith("SIM") else status] = (
            by_status.get(status.split()[0] if status.startswith("SIM") else status, 0) + 1
        )
        if status == "NO MATCH":
            no_match += 1
    return {"by_status": by_status, "no_match": no_match, "rows": len(values) - 1}


def _sheet_serial_to_iso(raw: str) -> str | None:
    text = str(raw).strip()
    if not text.isdigit():
        return None
    try:
        serial = int(text)
    except ValueError:
        return None
    if serial < 40_000 or serial > 60_000:
        return None
    dt = datetime(1899, 12, 30) + timedelta(days=serial)
    return dt.strftime("%Y-%m-%d")


def _empty_member_row(*, role: str, name: str, active: bool) -> dict:
    return {
        "role": role,
        "name": name,
        "active": active,
        "t1": "",
        "thp": None,
        "thp_display": "",
        "donations": 0,
        "kills": "",
        "kills_pct": None,
        "events": "",
        "ds": None,
        "cs": None,
        "season_activity": None,
        "season_display": "",
        "season_cats": {},
        "activity": None,
        "activity_display": "",
        "vs_flag": "",
    }


def build_members_from_base() -> list[dict]:
    """Roster immer aus DawN - Base (Role, Name, Active); Metriken leer bis Overlay."""
    ws = get_or_create_worksheet(MEMBERS_TAB)
    values = ws.get_all_values()
    members: list[dict] = []
    for row in values[1:]:
        if len(row) <= MEMBER_NAME_COL:
            continue
        name = row[MEMBER_NAME_COL].strip()
        if not name:
            continue
        role = row[MEMBER_ROLE_COL].strip() if len(row) > MEMBER_ROLE_COL else ""
        active = (
            row[MEMBER_ACTIVE_COL].strip() in ("1", "true", "True")
            if len(row) > MEMBER_ACTIVE_COL
            else False
        )
        members.append(_empty_member_row(role=role, name=name, active=active))
    return members


def legend_from_config() -> tuple[dict[str, str], dict]:
    from src.analyze.activity import _read_legend_config

    config_rows = load_config_rows()
    legend_config = _read_legend_config(config_rows)
    legend: dict[str, str] = {}
    for row in config_rows:
        if len(row) < 2:
            continue
        label = row[0].strip()
        if not label or label.lower() in ("legend", "value"):
            continue
        if _legend_key_for_label(label):
            legend[label] = row[1].strip()
    if not legend:
        for label, key, default, kind in LEGEND_ITEMS:
            val = legend_config.get(key)
            if val is None:
                continue
            if kind == "percent":
                legend[label] = f"{round(float(val) * 100)}%"
            else:
                legend[label] = _format_de_int(int(val))
    return legend, legend_config


def overlay_dashboard_members(base: list[dict], dash_members: list[dict]) -> None:
    """Dashboard-KPI-Spalten auf Base-Roster legen (Name-Key-Match)."""
    dash_by: dict[str, dict] = {}
    for row in dash_members:
        raw = str(row.get("name") or "").strip()
        if not raw:
            continue
        for key in (name_key(raw), sheet_name_key(raw)):
            if key:
                dash_by[key] = row
    for i, member in enumerate(base):
        raw = str(member.get("name") or "").strip()
        hit = dash_by.get(name_key(raw)) or dash_by.get(sheet_name_key(raw))
        if hit:
            base[i] = _merge_dashboard_member(member, hit, raw)


def ensure_members_from_base(core: dict) -> None:
    """Stellt sicher, dass members aus Base stammen; Dashboard nur als KPI-Overlay."""
    base = build_members_from_base()
    if not base:
        return
    overlay_dashboard_members(base, core.get("members") or [])
    core["members"] = base
    summary = dict(core.get("summary") or {})
    summary.update(_recompute_summary(base))
    core["summary"] = summary


def _dashboard_meta_formatted(ws) -> dict[str, str]:
    try:
        rows = ws.get("P1:Q6", value_render_option="FORMATTED_VALUE")
    except Exception:
        return {}
    meta: dict[str, str] = {}
    for row in rows:
        if len(row) >= 2 and str(row[0]).strip():
            key = str(row[0]).strip()
            val = str(row[1]).strip()
            if key == "VSLastDate":
                iso = _sheet_serial_to_iso(val)
                if iso:
                    val = iso
            meta[key] = val
    return meta


def fetch_sheet_matrices() -> dict:
    """VS/Kills/Donations/Compare matrices only (for CSV fallback export).

    Season categories are joined onto members via load_activity_inputs()
    (attach_season_cats) — no extra sheet reads here.
    """
    vs_vals = get_or_create_worksheet("VS").get_all_values()
    kills_vals = get_or_create_worksheet("Kills").get_all_values()
    donations_vals = get_or_create_worksheet("Donations").get_all_values()
    compare_vals = get_or_create_worksheet("VS Compare").get_all_values()
    opp_vals = get_or_create_worksheet("VS Opponent").get_all_values()
    missing_vals = get_or_create_worksheet("Missing Entries").get_all_values()
    return {
        "vs": parse_vs_sheet(vs_vals),
        "vs_compare": parse_vs_compare(compare_vals),
        "vs_opponent": parse_vs_sheet(opp_vals, recent_days=RECENT_MATRIX_COLS),
        "kills": parse_name_matrix(kills_vals, recent=RECENT_MATRIX_COLS, date_filter=_kw_label),
        "donations": parse_vs_sheet(donations_vals, recent_days=RECENT_MATRIX_COLS),
        "missing_entries": parse_missing_entries(missing_vals),
    }


def _vs_week_sum_from_values(values: dict, year: int, week: int) -> int:
    """Sum VS day scores whose ISO labels fall in (year, week)."""
    total = 0
    for lab, raw in (values or {}).items():
        if not _iso_date_label(lab) or raw is None:
            continue
        try:
            y, m, d = (int(p) for p in str(lab).split("-", 2))
            ic = date(y, m, d).isocalendar()
        except (TypeError, ValueError):
            continue
        if ic[0] == year and ic[1] == week:
            try:
                total += int(raw)
            except (TypeError, ValueError):
                continue
    return total


def attach_vs_scores_to_members(payload: dict) -> None:
    """Join sheets.vs Latest / week sum onto each member (mutates).

    Members historically only carried vs_flag; the UI resolves points via sheets.vs
    at runtime. Attaching vs_latest / vs_week_sum makes Woche/Gesamt self-contained
    even if the sheet join path fails in the browser.
    """
    sheets = payload.get("sheets") or {}
    vs_block = sheets.get("vs") or {}
    rows = vs_block.get("rows") or []
    members = payload.get("members") or []
    if not members:
        return

    meta = payload.get("meta") or {}
    try:
        year = int(meta.get("VSWeekYear") or 0)
        week = int(meta.get("VSWeekNumber") or 0)
    except (TypeError, ValueError):
        year = 0
        week = 0

    corrections = load_name_corrections()
    by_key: dict[str, dict] = {}
    for row in rows:
        raw = str(row.get("name") or "").strip()
        if not raw:
            continue
        for key in {
            _roster_dedupe_key(raw, corrections),
            name_key(raw),
            sheet_name_key(raw),
            latin_homoglyph_name_key(raw),
        }:
            if key and key not in by_key:
                by_key[key] = row

    matched = 0
    for member in members:
        name = str(member.get("name") or "").strip()
        row = None
        if name:
            for key in {
                _roster_dedupe_key(name, corrections),
                name_key(name),
                sheet_name_key(name),
                latin_homoglyph_name_key(name),
            }:
                if key and key in by_key:
                    row = by_key[key]
                    break
        if not row:
            member["vs_latest"] = None
            member["vs_week_sum"] = None
            member["vs_days"] = {}
            continue

        latest = row.get("latest")
        try:
            latest_i = int(latest) if latest is not None else None
        except (TypeError, ValueError):
            latest_i = None

        day_vals: dict[str, int] = {}
        for lab, raw in (row.get("values") or {}).items():
            if not _iso_date_label(lab) or raw is None:
                continue
            try:
                day_vals[str(lab)] = int(raw)
            except (TypeError, ValueError):
                continue

        week_sum = 0
        if year > 0 and week > 0:
            week_sum = _vs_week_sum_from_values(day_vals, year, week)
        # Sheet Latest is the week stand when only one day column exists.
        if week_sum <= 0 and latest_i:
            week_sum = latest_i

        member["vs_latest"] = latest_i
        member["vs_week_sum"] = week_sum if week_sum > 0 else latest_i
        member["vs_days"] = day_vals
        matched += 1

    if rows:
        print(
            f"attach_vs_scores: {matched}/{len(members)} members with VS points "
            f"(sheet rows={len(rows)}, week={year}-W{week})",
            file=sys.stderr,
        )


def attach_sheet_matrices(payload: dict) -> None:
    """Merge live sheet tabs into payload (mutates). Keeps CSV member rows if present."""
    try:
        payload["sheets"] = {**(payload.get("sheets") or {}), **fetch_sheet_matrices()}
        attach_vs_scores_to_members(payload)
        attach_season_cats_to_members(payload)
    except Exception as exc:
        print(f"Sheet matrix attach skipped ({exc})", file=sys.stderr)


def fetch_all_tabs() -> dict:
    legend, legend_config = legend_from_config()
    members = build_members_from_base()
    meta: dict[str, str] = {}

    thp_vals = get_or_create_worksheet("THP").get_all_values()
    enrich_dashboard_thp(members, thp_values=thp_vals)

    vs_vals = get_or_create_worksheet("VS").get_all_values()
    kills_vals = get_or_create_worksheet("Kills").get_all_values()
    donations_vals = get_or_create_worksheet("Donations").get_all_values()
    compare_vals = get_or_create_worksheet("VS Compare").get_all_values()
    opp_vals = get_or_create_worksheet("VS Opponent").get_all_values()
    missing_vals = get_or_create_worksheet("Missing Entries").get_all_values()
    ocr_vals = get_or_create_worksheet("OCR Issues").get_all_values()
    ds_vals = get_or_create_worksheet("DS - Master").get_all_values()
    cs_vals = get_or_create_worksheet("CS - Master").get_all_values()
    events_vals = get_or_create_worksheet("Events").get_all_values()

    ds_block = parse_cs_ds_master(ds_vals)
    cs_block = parse_cs_ds_master(cs_vals)
    events_block = parse_events_tab(events_vals)

    enrich_members_cs_ds_events(
        members,
        ds_rows=(ds_block or {}).get("rows") or [],
        cs_rows=(cs_block or {}).get("rows") or [],
        events_members=(events_block or {}).get("members") or [],
    )
    # enrich_members_kpis → load_activity_inputs already reads the 4 Season tabs
    # and attaches member.season_cats (no second Season get_all_values here).
    meta.update(enrich_members_kpis(members))

    summary = _recompute_summary(members)
    summary.update(_event_summary(members))

    sheets = {
        "vs": parse_vs_sheet(vs_vals),
        "vs_compare": parse_vs_compare(compare_vals),
        "vs_opponent": parse_vs_sheet(opp_vals, recent_days=RECENT_MATRIX_COLS),
        "kills": parse_name_matrix(kills_vals, recent=RECENT_MATRIX_COLS, date_filter=_kw_label),
        "donations": parse_vs_sheet(donations_vals, recent_days=RECENT_MATRIX_COLS),
        "missing_entries": parse_missing_entries(missing_vals),
        "ocr_issues_summary": parse_ocr_issues_summary(ocr_vals),
        "ds_master": ds_block,
        "cs_master": cs_block,
        "events": events_block,
    }
    core = {
        "legend": legend,
        "legend_config": legend_config,
        "meta": meta,
        "members": members,
        "summary": summary,
    }
    payload = finalize_dashboard_payload({**core, "sheets": sheets})
    attach_vs_scores_to_members(payload)
    return payload


def load_links_config() -> dict:
    path = ROOT / "dawn-important-links" / "config.json"
    data = __import__("json").loads(path.read_text(encoding="utf-8"))
    links = []
    for item in data.get("links", []):
        if not isinstance(item, dict):
            continue
        url = str(item.get("url", "")).strip()
        name = str(item.get("name", "")).strip()
        if not url or not name:
            continue
        entry = {"name": name, "url": url}
        desc = str(item.get("desc", "")).strip()
        if desc:
            entry["desc"] = desc
        cat = str(item.get("category", "")).strip()
        if cat:
            entry["category"] = cat
        links.append(entry)
    return {
        "title": str(data.get("title", "DawN")).strip(),
        "tagline": str(data.get("tagline", "")).strip(),
        "links": links,
    }


def stamp_payload(payload: dict, *, source: str) -> dict:
    now_utc = datetime.now(timezone.utc)
    now_berlin = now_utc.astimezone(BERLIN)
    payload["generated_at"] = now_utc.strftime("%Y-%m-%dT%H:%M:%SZ")
    payload["stand_berlin"] = now_berlin.strftime("%d.%m.%Y, %H:%M")
    payload["source"] = source
    return payload


def _roster_dedupe_key(name: str, corrections: dict[str, str]) -> str:
    text = str(name or "").strip()
    if not text:
        return ""
    canon = _resolve_correction_chain(text, corrections)
    for candidate in (canon, text):
        key = latin_homoglyph_name_key(candidate)
        if key:
            return key
    return name_key(canon) or name_key(text)


def _prefer_display_name(a: str, b: str) -> str:
    """Bevorzugt rein lateinische Schreibweise gegenüber Kyrillisch-Lookalikes."""
    if not a:
        return b
    if not b:
        return a

    def _cyrillic_count(s: str) -> int:
        return sum(1 for c in s if "\u0400" <= c <= "\u04FF")

    ca, cb = _cyrillic_count(a), _cyrillic_count(b)
    if ca != cb:
        return a if ca < cb else b
    return a if len(a) >= len(b) else b


def _merge_dashboard_member(primary: dict, other: dict, canon_name: str) -> dict:
    merged = dict(primary)
    merged["name"] = _prefer_display_name(
        str(merged.get("name") or ""),
        _prefer_display_name(canon_name, str(other.get("name") or "")),
    )
    merged["active"] = bool(merged.get("active")) or bool(other.get("active"))
    for field in ("donations", "thp", "vs_latest", "vs_week_sum"):
        a, b = merged.get(field), other.get(field)
        if isinstance(a, (int, float)) and isinstance(b, (int, float)):
            merged[field] = max(a, b)
        elif a is None and b is not None:
            merged[field] = b
    for field in ("activity", "season_activity", "kills_pct"):
        a, b = merged.get(field), other.get(field)
        if a is None:
            merged[field] = b
        elif b is not None and b > a:
            merged[field] = b
    for field in ("kills", "kills_display", "thp_display", "events", "t1", "vs_flag"):
        if not str(merged.get(field) or "").strip() and str(other.get(field) or "").strip():
            merged[field] = other[field]
    for nest in ("ds_master", "cs_master", "generals_trial"):
        if not merged.get(nest) and other.get(nest):
            merged[nest] = other[nest]
    for flag in ("ds", "cs"):
        if merged.get(flag) is None and other.get(flag) is not None:
            merged[flag] = other[flag]
    return merged


def _dedupe_roster_members(members: list[dict]) -> list[dict]:
    corrections = load_name_corrections()
    by_key: dict[str, dict] = {}
    order: list[str] = []
    for member in members:
        raw = str(member.get("name") or "").strip()
        if not raw:
            continue
        canon = _resolve_correction_chain(raw, corrections)
        key = _roster_dedupe_key(raw, corrections)
        if not key:
            continue
        if key not in by_key:
            row = dict(member)
            row["name"] = _prefer_display_name(canon, raw)
            by_key[key] = row
            order.append(key)
        else:
            by_key[key] = _merge_dashboard_member(by_key[key], member, canon)
    return [by_key[k] for k in order]


def _recompute_summary(members: list[dict]) -> dict:
    active = sum(1 for m in members if m.get("active"))
    with_activity = [m["activity"] for m in members if m.get("activity") is not None]
    avg_activity = sum(with_activity) / max(len(with_activity), 1)
    vs_ok = sum(1 for m in members if m.get("vs_flag") == "OK")
    vs_warn = sum(
        1
        for m in members
        if m.get("vs_flag")
        and m.get("vs_flag") != "OK"
        and "below" not in str(m.get("vs_flag")).lower()
    )
    vs_below = sum(
        1 for m in members if "below" in str(m.get("vs_flag")).lower()
    )
    return {
        "members_total": len(members),
        "members_active": active,
        "activity_avg": round(avg_activity, 4),
        "vs_ok": vs_ok,
        "vs_other": vs_warn,
        "vs_below_quota": vs_below,
    }


def finalize_dashboard_payload(payload: dict) -> dict:
    apply_roster_display_names(payload)
    members = payload.get("members") or []
    deduped = _dedupe_roster_members(members)
    if len(deduped) != len(members):
        payload["members"] = deduped
        summary = dict(payload.get("summary") or {})
        summary.update(_recompute_summary(deduped))
        summary.update(_event_summary(deduped))
        payload["summary"] = summary
    return payload
